"""Measurement engines: ICMP (system ping), TCP connect and HTTP (curl)."""

import os
import platform
import re
import shutil
import socket
import subprocess
import threading
import time
from collections import Counter
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from .dns import DNSResolver
from .models import PingResult, StageStats
from .stats import StatisticsEngine


class PingEngine:
    """
    Proxy notes:
      - Proxy applies to HTTP method only.
      - ICMP is a raw protocol and cannot traverse HTTP/SOCKS proxies.
      - TCP currently does not route through proxy (would require SOCKS handshake).
    """

    PROXY_URL: Optional[str] = None
    PROXY_USER: Optional[str] = None
    PROXY_PASS: Optional[str] = None

    NULL_DEVICE = 'NUL' if platform.system().lower() == 'windows' else '/dev/null'

    @staticmethod
    def set_proxy(url: str, user: Optional[str] = None, password: Optional[str] = None):
        PingEngine.PROXY_URL = url
        PingEngine.PROXY_USER = user
        PingEngine.PROXY_PASS = password

    @staticmethod
    def clear_proxy():
        PingEngine.PROXY_URL = None
        PingEngine.PROXY_USER = None
        PingEngine.PROXY_PASS = None

    # Trusted directories for system binaries (H4): a fake ping/curl
    # earlier in PATH (e.g. in an untrusted working directory) must
    # never be executed.
    _TRUSTED_DIRS_POSIX = (
        '/usr/bin', '/bin', '/usr/sbin', '/sbin',
        '/usr/local/bin', '/opt/homebrew/bin', '/opt/local/bin',
    )
    _binary_cache: Dict[str, Optional[str]] = {}

    @staticmethod
    def _resolve_binary(name: str) -> Optional[str]:
        """Absolute path of ping/curl from a trusted system dir, or None."""
        if name in PingEngine._binary_cache:
            return PingEngine._binary_cache[name]
        found = None
        if platform.system().lower() == 'windows':
            system_root = os.environ.get('SystemRoot', r'C:\Windows')
            candidate = os.path.join(system_root, 'System32', name + '.exe')
            if os.path.isfile(candidate):
                found = candidate
        else:
            found = shutil.which(
                name, path=os.pathsep.join(PingEngine._TRUSTED_DIRS_POSIX))
        PingEngine._binary_cache[name] = found
        return found

    @staticmethod
    def _build_proxy_url() -> Optional[str]:
        """Credential-free proxy URL (safe for argv/logs).

        Credentials are never embedded here (C2): they reach curl
        only through the stdin config from _proxy_curl_config().
        Credentials embedded in PROXY_URL itself are stripped, not
        used; the CLI rejects them outright.
        """
        if not PingEngine.PROXY_URL:
            return None

        parsed = urlparse(PingEngine.PROXY_URL)
        scheme = parsed.scheme
        host = parsed.hostname
        port = parsed.port
        if not scheme or not host or not port:
            return None

        if ':' in host and not host.startswith('['):
            host_part = f"[{host}]"
        else:
            host_part = host

        return f"{scheme}://{host_part}:{port}"

    @staticmethod
    def _curl_config_escape(value: str) -> str:
        return value.replace('\\', '\\\\').replace('"', '\\"')

    @staticmethod
    def _proxy_curl_config() -> Optional[str]:
        """curl config text carrying the proxy (and credentials).

        Delivered via `curl -K -` on stdin so the password never
        appears in the process list (C2).
        """
        proxy_url = PingEngine._build_proxy_url()
        if not proxy_url:
            return None
        lines = [f'proxy = "{PingEngine._curl_config_escape(proxy_url)}"']
        if PingEngine.PROXY_USER:
            user = PingEngine.PROXY_USER
            if PingEngine.PROXY_PASS:
                user = f"{user}:{PingEngine.PROXY_PASS}"
            lines.append(
                f'proxy-user = "{PingEngine._curl_config_escape(user)}"')
        return '\n'.join(lines) + '\n'

    @staticmethod
    def _build_http_url(target: Dict[str, Any]) -> Optional[str]:
        """Rebuild an http(s) URL from a parsed target, or None.

        Defense in depth for C1: even if a caller bypasses
        TargetParser, only http/https is ever handed to curl, and
        IPv6 hosts are bracketed.
        """
        host = target.get('host') or ''
        scheme = (target.get('scheme') or 'https').lower()
        if scheme not in ('http', 'https') or not host:
            return None
        if host.startswith('-') or any(
                c.isspace() or ord(c) < 32 for c in host):
            return None
        host_part = host
        if ':' in host and not host.startswith('['):
            host_part = f'[{host}]'
        url = f'{scheme}://{host_part}'
        if target.get('port'):
            url += f":{target['port']}"
        url += target.get('path') or '/'
        if target.get('query'):
            url += f"?{target['query']}"
        return url

    @staticmethod
    def proxy_display_url() -> Optional[str]:
        """Proxy URL without credentials, safe for logs."""
        if not PingEngine.PROXY_URL:
            return None
        parsed = urlparse(PingEngine.PROXY_URL)
        if not parsed.scheme or not parsed.hostname:
            return 'proxy (unparsable URL)'
        host = parsed.hostname
        if ':' in host and not host.startswith('['):
            host = f"[{host}]"
        port = f":{parsed.port}" if parsed.port else ''
        return f"{parsed.scheme}://{host}{port}"

    @staticmethod
    def _finalize(r: PingResult):
        """Compute stats, score, grade, and set default status."""
        if not r.times:
            r.packet_loss = 100.0
            r.test_success = False
            r.score = 0.0
            if r.grade is None:
                r.grade = 'Failed'
            if r.status == 'OK':
                r.status = 'Failed'
            return

        st = StatisticsEngine.basic_stats(r.times)
        r.avg = st.get('avg')
        r.min = st.get('min')
        r.max = st.get('max')
        r.jitter = st.get('jitter')
        r.p50 = st.get('p50')
        r.p95 = st.get('p95')
        r.p99 = st.get('p99')

        if r.attempts > 0:
            r.packet_loss = round(
                ((r.attempts - r.successes) / r.attempts) * 100.0, 1
            )

        r.score = StatisticsEngine.calculate_score(r)
        r.grade = StatisticsEngine.get_grade(r.score)

        if r.status in ('OK', '') or r.status is None:
            if r.packet_loss == 0:
                r.status = 'OK'
            elif r.packet_loss < 20:
                r.status = 'Partial'
            else:
                r.status = 'High Loss'

    # ------------------------------------------------------------------
    # ICMP
    # ------------------------------------------------------------------
    @staticmethod
    def ping_icmp(host: str, count: int, timeout: float,
                  stop_event: threading.Event) -> PingResult:
        r = PingResult(target=host, method='ICMP')
        r.attempts = count

        ip, family, dns_ms, dns_err = DNSResolver.resolve(host, timeout)
        if dns_ms is not None:
            r.dns = StageStats(avg=dns_ms, min=dns_ms, max=dns_ms,
                               p50=dns_ms, p95=dns_ms, p99=dns_ms, samples=1)
        if dns_err:
            r.error = f'DNS: {dns_err}'
            r.status = 'DNS Error'
            return r
        r.resolved_ip = ip
        r.ip_family = family

        ping_bin = PingEngine._resolve_binary('ping')
        if not ping_bin:
            r.error = 'ping not found in a trusted system directory'
            r.status = 'Error'
            return r

        system = platform.system().lower()
        if system == 'windows':
            w_ms = max(1, int(round(timeout * 1000)))
            cmd = [ping_bin, '-n', str(count), '-w', str(w_ms), '--', host]
        elif system == 'darwin':
            w_ms = max(1, int(round(timeout * 1000)))
            cmd = [ping_bin, '-c', str(count), '-W', str(w_ms), '--', host]
        else:
            cmd = [ping_bin, '-c', str(count), '-W', f'{timeout:.2f}',
                   '--', host]

        process = None
        try:
            process = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
            )

            start = time.time()
            overall = count * timeout + 10

            while process.poll() is None:
                if stop_event.is_set():
                    process.kill()
                    process.wait()
                    r.error = 'Cancelled'
                    r.status = 'Cancelled'
                    return r
                if time.time() - start > overall:
                    process.kill()
                    process.wait()
                    r.error = 'Timeout'
                    r.status = 'Timeout'
                    return r
                time.sleep(0.05)

            stdout, stderr = process.communicate()
            output = stdout + stderr

            # Only reply lines (time=..ms) count as replies. The summary
            # line (rtt min/avg/max/mdev = ...) must not be counted:
            # its numbers are statistics, not individual pings.
            times: List[float] = []
            for m in re.findall(r'time[=<]\s*(\d+(?:[.,]\d+)?)\s*ms',
                                output, re.IGNORECASE):
                try:
                    v = float(m.replace(',', '.'))
                    if 0 <= v <= 10000:
                        times.append(v)
                except ValueError:
                    continue
            times = times[:count]

            if not times:
                lower = output.lower()
                if 'unreachable' in lower:
                    r.error, r.status = 'Host unreachable', 'Unreachable'
                elif 'could not find host' in lower or 'unknown host' in lower:
                    r.error, r.status = 'DNS resolution failed', 'DNS Error'
                elif 'timed out' in lower or 'timeout' in lower:
                    r.error, r.status = 'Request timeout', 'Timeout'
                else:
                    r.error, r.status = 'No response', 'No Response'
                return r

            r.reachable = True
            r.test_success = True
            r.times = times
            r.successes = len(times)
            r.status = 'OK'
            PingEngine._finalize(r)
            return r

        except Exception as e:
            if process:
                try:
                    process.kill()
                except Exception:
                    pass
            r.error = str(e)[:80]
            r.status = 'Error'
            return r

    # ------------------------------------------------------------------
    # TCP
    # ------------------------------------------------------------------
    @staticmethod
    def ping_tcp(host: str, port: int, count: int, timeout: float,
                 stop_event: threading.Event) -> PingResult:
        r = PingResult(target=host, method=f'TCP:{port}')
        r.port = port
        r.attempts = count

        ip, family, dns_ms, dns_err = DNSResolver.resolve(host, timeout)
        if dns_ms is not None:
            r.dns = StageStats(avg=dns_ms, min=dns_ms, max=dns_ms,
                               p50=dns_ms, p95=dns_ms, p99=dns_ms, samples=1)
        if dns_err:
            r.error = f'DNS: {dns_err}'
            r.status = 'DNS Error'
            return r
        r.resolved_ip = ip
        r.ip_family = family

        af = socket.AF_INET6 if family == 'IPv6' else socket.AF_INET

        times: List[float] = []
        connect_samples: List[float] = []
        refused = 0
        timeouts = 0
        errors = 0

        for _ in range(count):
            if stop_event.is_set():
                r.error = 'Cancelled'
                r.status = 'Cancelled'
                return r

            try:
                start = time.perf_counter()
                sock = socket.socket(af, socket.SOCK_STREAM)
                sock.settimeout(timeout)
                try:
                    if family == 'IPv6':
                        sock.connect((ip, port, 0, 0))
                    else:
                        sock.connect((ip, port))
                    elapsed = (time.perf_counter() - start) * 1000
                    times.append(elapsed)
                    connect_samples.append(elapsed)
                    r.successes += 1
                except ConnectionRefusedError:
                    refused += 1
                except socket.timeout:
                    timeouts += 1
                except socket.gaierror:
                    errors += 1
                except OSError:
                    errors += 1
                finally:
                    try:
                        sock.close()
                    except Exception:
                        pass
            except Exception:
                errors += 1
                continue

        if times:
            r.reachable = True
            r.test_success = True
            r.times = times
            r.successes = len(times)
            r.status = 'OK'
            r.connect = StatisticsEngine.stage_stats(connect_samples)
            PingEngine._finalize(r)
            return r

        if refused > 0:
            r.reachable = True
            r.test_success = False
            r.status = 'Refused'
            r.error = 'Port closed (host reachable)'
            r.packet_loss = 100.0
            r.score = 0.0
            # Same grade _finalize() assigns to any result with no
            # samples: the host answered, but no measurement exists,
            # so there is nothing to score. (Was 'Poor', which
            # disagreed with _finalize().)
            r.grade = 'Failed'
            return r

        if timeouts > 0:
            r.status = 'Timeout'
            r.error = 'Connection timeout'
        elif errors > 0:
            r.status = 'Error'
            r.error = 'Connection error'
        else:
            r.status = 'Failed'
            r.error = 'No TCP connection'

        return r

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------
    @staticmethod
    def ping_http(target: Dict[str, Any], count: int, timeout: float,
                  stop_event: threading.Event) -> PingResult:
        host = target['host']
        port = target.get('port')

        r = PingResult(target=host, method='HTTP')
        r.port = port
        r.attempts = count

        url = PingEngine._build_http_url(target)
        if url is None:
            r.error = 'Invalid target (only http/https URLs are allowed)'
            r.status = 'Error'
            return r

        ip, family, dns_ms, dns_err = DNSResolver.resolve(host, timeout)
        if dns_ms is not None:
            r.dns = StageStats(avg=dns_ms, min=dns_ms, max=dns_ms,
                               p50=dns_ms, p95=dns_ms, p99=dns_ms, samples=1)
        if dns_err:
            r.error = f'DNS: {dns_err}'
            r.status = 'DNS Error'
            return r
        r.resolved_ip = ip
        r.ip_family = family

        curl_bin = PingEngine._resolve_binary('curl')
        if not curl_bin:
            r.error = 'curl not installed (required for HTTP)'
            r.status = 'Error'
            return r
        try:
            # -q first: never read ~/.curlrc (H4).
            subprocess.run([curl_bin, '-q', '--version'],
                           stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=2, check=True)
        except Exception:
            r.error = 'curl not installed (required for HTTP)'
            r.status = 'Error'
            return r

        curl_fmt = '%{time_total}|%{http_code}|%{time_connect}|%{time_starttransfer}'

        total_samples: List[float] = []
        connect_samples: List[float] = []
        ttfb_samples: List[float] = []
        status_codes: List[int] = []
        last_curl_error: Optional[str] = None

        # Proxy (with credentials) goes to curl via stdin config,
        # never argv, so it cannot leak via the process list (C2).
        proxy_config = PingEngine._proxy_curl_config()
        timeout_str = f'{timeout:.2f}'

        for _ in range(count):
            if stop_event.is_set():
                r.error = 'Cancelled'
                r.status = 'Cancelled'
                return r

            cmd = [
                # -q must be first: ignore ~/.curlrc (H4).
                curl_bin, '-q', '-s', '-L', '-o', PingEngine.NULL_DEVICE,
                '-w', curl_fmt,
                # Only http/https, including after redirects (C1);
                # bounded redirects and response size (C12).
                '--proto', '=http,https',
                '--proto-redir', '=http,https',
                '--max-redirs', '5',
                '--max-filesize', '1048576',
                '--connect-timeout', timeout_str,
                '--max-time', timeout_str,
            ]
            if proxy_config:
                cmd.extend(['-K', '-'])
            cmd.extend(['--', url])

            process = None
            try:
                process = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE if proxy_config
                    else subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
                )
                if proxy_config:
                    # Small config: write it and close stdin now so
                    # curl can start; communicate() below then only
                    # drains stdout/stderr.
                    try:
                        process.stdin.write(proxy_config)
                    except (BrokenPipeError, OSError):
                        pass
                    finally:
                        try:
                            process.stdin.close()
                        except Exception:
                            pass
                start = time.time()
                overall = timeout + 5
                while process.poll() is None:
                    if stop_event.is_set():
                        process.kill()
                        process.wait()
                        r.error = 'Cancelled'
                        r.status = 'Cancelled'
                        return r
                    if time.time() - start > overall:
                        process.kill()
                        process.wait()
                        break
                    time.sleep(0.05)

                stdout, stderr = process.communicate()

                if process.returncode != 0:
                    if stderr.strip():
                        last_curl_error = stderr.strip().splitlines()[-1][:100]
                    continue

                if not stdout:
                    continue

                parts = stdout.strip().split('|')
                if len(parts) != 4:
                    continue

                try:
                    total_s = float(parts[0])
                    code = int(parts[1])
                    connect_s = float(parts[2]) if parts[2] else 0.0
                    ttfb_s = float(parts[3]) if parts[3] else 0.0
                except ValueError:
                    continue

                if code <= 0:
                    continue

                total_ms = total_s * 1000.0
                if not (0 < total_ms <= 60000):
                    continue

                total_samples.append(total_ms)
                r.successes += 1
                status_codes.append(code)

                if connect_s > 0:
                    connect_samples.append(connect_s * 1000.0)
                if ttfb_s > 0:
                    ttfb_samples.append(ttfb_s * 1000.0)

            except Exception:
                if process:
                    try:
                        process.kill()
                    except Exception:
                        pass
                continue

        if not total_samples:
            r.error = 'No HTTP response'
            if last_curl_error:
                r.error += f' ({last_curl_error})'
            r.status = 'Failed'
            return r

        r.reachable = True
        r.test_success = True
        r.times = total_samples

        r.connect = StatisticsEngine.stage_stats(connect_samples)
        r.ttfb = StatisticsEngine.stage_stats(ttfb_samples)
        r.total = StatisticsEngine.stage_stats(total_samples)

        if status_codes:
            dist = Counter(status_codes)
            r.http_status_distribution = dict(dist)

            unique = list(dist.keys())
            # Representative status is the most common code, not the max:
            # a mix of 200 and 500 must not be reported as just 500.
            r.http_status = dist.most_common(1)[0][0]

            r.http_status_text = {
                200: 'OK', 201: 'Created', 204: 'No Content',
                301: 'Moved Permanently', 302: 'Found',
                304: 'Not Modified', 400: 'Bad Request',
                401: 'Unauthorized', 403: 'Forbidden',
                404: 'Not Found', 429: 'Too Many Requests',
                500: 'Internal Server Error', 502: 'Bad Gateway',
                503: 'Service Unavailable', 504: 'Gateway Timeout',
            }.get(r.http_status, '')

            r.application_ok = 200 <= r.http_status < 400

            if len(unique) == 1:
                if r.application_ok:
                    r.status = 'OK'
                else:
                    txt = r.http_status_text or ''
                    r.status = f'HTTP {r.http_status} {txt}'.strip()
            elif all(200 <= c < 400 for c in unique):
                r.status = 'Mixed 2xx/3xx'
            else:
                parts = ', '.join(
                    f"{c}x{n}" for c, n in sorted(dist.items())
                )
                r.status = f'Mixed: {parts}'
        else:
            r.status = 'OK'

        PingEngine._finalize(r)
        return r

    # ------------------------------------------------------------------
    # Dispatcher
    # ------------------------------------------------------------------
    @staticmethod
    def ping_host(target: Dict[str, Any], method: str, count: int, timeout: float,
                  stop_event: threading.Event) -> PingResult:
        host = target['host']
        if stop_event.is_set():
            return PingResult(target=host, method=method, status='Cancelled')

        # A host starting with '-' must never reach a subprocess as an
        # option (option injection via a targets file).
        if not host or host.startswith('-'):
            return PingResult(target=host, method=method,
                              status='Error', error='Invalid host')

        if method == 'ICMP':
            return PingEngine.ping_icmp(host, count, timeout, stop_event)
        elif method == 'TCP':
            port = target.get('port', 443)
            return PingEngine.ping_tcp(host, port, count, timeout, stop_event)
        elif method == 'HTTP':
            return PingEngine.ping_http(target, count, timeout, stop_event)

        r = PingResult(target=host, method=method)
        r.error = 'Unknown method'
        r.status = 'Error'
        return r
