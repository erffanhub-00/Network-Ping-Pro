#!/usr/bin/env python3
"""Security regression tests (audit 2026-12-10: C1, C2, C5, C8,
C12, H1, H3-H7, D2, D4, D5)."""

import csv
import os
import stat
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from network_ping_pro import (
    DNSResolver,
    PingEngine,
    PingResult,
    PingRunner,
    Renderer,
    TargetParser,
    build_parser,
    clamp_args,
    load_targets_from_file,
)
from network_ping_pro.runner import csv_safe

REPO = Path(__file__).resolve().parent


@pytest.fixture
def stop_event():
    return threading.Event()


@pytest.fixture(autouse=True)
def clean_proxy():
    PingEngine.clear_proxy()
    yield
    PingEngine.clear_proxy()


def _runner(argv):
    parser = build_parser()
    args = clamp_args(parser.parse_args(argv))
    args.targets = '\n'.join(args.targets)
    return PingRunner(args)


def _fake_http_proc():
    proc = MagicMock()
    proc.poll.return_value = 0
    proc.returncode = 0
    proc.communicate.return_value = ('0.120|200|0.010|0.050', '')
    return proc


# --- C1: scheme allowlist -------------------------------------------

@pytest.mark.parametrize('value', [
    'file://localhost/etc/passwd',
    'dict://127.0.0.1:11211/stats',
    'gopher://127.0.0.1/x',
    'ftp://example.com/file',
    'https://user:pass@example.com/',
    'http://user@example.com/',
])
def test_non_http_schemes_and_url_credentials_rejected(value):
    assert TargetParser.parse_target(value) is None


@pytest.mark.parametrize('value,scheme', [
    ('http://example.com/', 'http'),
    ('https://example.com/', 'https'),
    ('HTTPS://example.com/', 'https'),
])
def test_http_schemes_allowed(value, scheme):
    assert TargetParser.parse_target(value)['scheme'] == scheme


def test_ping_http_rejects_file_scheme_directly(stop_event):
    with patch('subprocess.Popen') as mock_popen:
        r = PingEngine.ping_http(
            {'host': 'localhost', 'scheme': 'file', 'port': None,
             'path': '/etc/passwd', 'query': ''},
            1, 1, stop_event)
    assert r.status == 'Error'
    mock_popen.assert_not_called()


def test_ipv6_http_url_bracketed():
    url = PingEngine._build_http_url(
        {'host': '::1', 'scheme': 'https', 'port': 8443,
         'path': '/', 'query': ''})
    assert url == 'https://[::1]:8443/'


# --- C1/C2/H4: curl argv hardening, proxy via stdin -----------------

def test_curl_argv_hardened_and_proxy_creds_on_stdin(stop_event):
    PingEngine.set_proxy('socks5://127.0.0.1:10808', 'alice', 's3cret!')
    proc = _fake_http_proc()
    with patch.object(DNSResolver, 'resolve',
                      return_value=('1.2.3.4', 'IPv4', 1.0, None)):
        with patch('subprocess.run'):
            with patch('subprocess.Popen', return_value=proc) as mock_popen:
                r = PingEngine.ping_http(
                    {'host': 'example.com', 'scheme': 'https',
                     'port': None, 'path': '/', 'query': ''},
                    1, 1, stop_event)
    assert r.test_success is True
    cmd = mock_popen.call_args[0][0]
    assert cmd[1] == '-q'  # first arg: ignore ~/.curlrc
    assert cmd[cmd.index('--proto') + 1] == '=http,https'
    assert cmd[cmd.index('--proto-redir') + 1] == '=http,https'
    assert cmd[cmd.index('--max-redirs') + 1] == '5'
    assert cmd[cmd.index('--max-filesize') + 1] == '1048576'
    assert cmd[-2] == '--'
    assert cmd[-1] == 'https://example.com/'
    # No credentials (or -x) anywhere in argv.
    assert '-x' not in cmd
    assert not any('s3cret' in a or 'alice' in a for a in cmd)
    # Credentials delivered via stdin config, then stdin closed.
    assert cmd[cmd.index('-K') + 1] == '-'
    written = proc.stdin.write.call_args[0][0]
    assert 'proxy = "socks5://127.0.0.1:10808"' in written
    assert 'proxy-user = "alice:s3cret!"' in written
    proc.stdin.close.assert_called()


def test_proxy_config_escapes_quotes_and_backslashes():
    PingEngine.set_proxy('http://127.0.0.1:8080', 'u"s', 'p\\w')
    config = PingEngine._proxy_curl_config()
    assert 'proxy-user = "u\\"s:p\\\\w"' in config


def test_embedded_proxy_credentials_rejected(capsys):
    runner = _runner(['-m', 'HTTP', '--proxy',
                      'socks5://user:s3cret@127.0.0.1:10808',
                      'example.com'])
    with patch.object(PingEngine, 'ping_host') as mock_ping:
        assert runner.run() == 2
    mock_ping.assert_not_called()
    assert 's3cret' not in capsys.readouterr().out


# --- C5/C12: caps -----------------------------------------------------

def test_parse_sites_target_cap():
    ok = ','.join(f'host{i}.example.com' for i in range(500))
    assert len(TargetParser.parse_sites(ok)) == 500
    too_many = ','.join(f'host{i}.example.com' for i in range(501))
    with pytest.raises(ValueError):
        TargetParser.parse_sites(too_many)


def test_targets_file_size_cap(tmp_path):
    f = tmp_path / 'targets.txt'
    f.write_text('a.example.com\n' * 100_000, encoding='utf-8')
    assert f.stat().st_size > 1024 * 1024
    with pytest.raises(ValueError):
        load_targets_from_file(str(f))


def test_total_probes_cap(capsys):
    hosts = [f'host{i}.example.com' for i in range(101)]
    runner = _runner(['-c', '200'] + hosts)
    with patch.object(PingEngine, 'ping_host') as mock_ping:
        assert runner.run() == 2
    mock_ping.assert_not_called()
    assert 'Too many probes' in capsys.readouterr().out


def test_overlong_target_rejected():
    assert TargetParser.parse_target('a' * 300 + '.example.com') is None
    assert TargetParser.parse_target(
        'https://example.com/' + 'a' * 3000) is None


# --- C8: CSV formula injection ---------------------------------------

@pytest.mark.parametrize('value', [
    '=2+5', '+2+5', '-2+5', '@SUM(1)', '\t=2+5', '  =2+5', '\r=2+5',
])
def test_csv_safe_prefixes_formulas(value):
    assert csv_safe(value) == "'" + value


@pytest.mark.parametrize('value', ['example.com', 'OK', '', 3.5, -2.5, None])
def test_csv_safe_leaves_normal_values(value):
    assert csv_safe(value) == value


def test_csv_export_sanitizes_cells(tmp_path):
    runner = _runner(['example.com'])
    r = PingResult(target='=2+5', method='ICMP', status='@SUM(1)',
                   error='\t=cmd')
    runner.results = [r]
    out = tmp_path / 'out.csv'
    assert runner._export_csv(str(out)) is True
    with open(out, newline='', encoding='utf-8') as f:
        row = next(csv.DictReader(f))
    assert row['Target'] == "'=2+5"
    assert row['Status'] == "'@SUM(1)"
    assert row['Error'] == "'\t=cmd"


# --- H5: export symlink / permissions --------------------------------

def test_export_refuses_symlink(tmp_path):
    victim = tmp_path / 'victim.txt'
    victim.write_text('original', encoding='utf-8')
    link = tmp_path / 'out.csv'
    try:
        link.symlink_to(victim)
    except (OSError, NotImplementedError):
        pytest.skip('symlinks not available')
    runner = _runner(['example.com'])
    runner.results = [PingResult(target='example.com', method='ICMP')]
    assert runner._export_csv(str(link)) is False
    assert victim.read_text(encoding='utf-8') == 'original'


@pytest.mark.skipif(os.name != 'posix', reason='POSIX file modes')
def test_export_file_mode_0600(tmp_path):
    runner = _runner(['example.com'])
    runner.results = [PingResult(target='example.com', method='ICMP')]
    out = tmp_path / 'out.csv'
    assert runner._export_csv(str(out)) is True
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


# --- H4/H6: trusted binaries, terminal sanitization ------------------

def test_resolve_binary_ignores_path(tmp_path, monkeypatch):
    fake = tmp_path / 'curl'
    fake.write_text('#!/bin/sh\n', encoding='utf-8')
    fake.chmod(0o755)
    monkeypatch.setenv('PATH', str(tmp_path))
    PingEngine._binary_cache.pop('curl', None)
    try:
        resolved = PingEngine._resolve_binary('curl')
    finally:
        PingEngine._binary_cache.pop('curl', None)
    assert resolved != str(fake)


def test_renderer_sanitize_strips_ansi_and_controls():
    assert Renderer.sanitize('a\x1b[2Jb\x07c\nd') == 'a [2Jb c d'
    assert Renderer.sanitize(None) == ''


# --- H1/H3/H7/D2/D4/D5: repo hardening files -------------------------

def test_workflow_least_privilege():
    ci = (REPO / '.github/workflows/ci.yml').read_text(encoding='utf-8')
    assert 'permissions:\n  contents: read' in ci
    assert 'persist-credentials: false' in ci


def test_ci_dependencies_pinned():
    pyproject = (REPO / 'pyproject.toml').read_text(encoding='utf-8')
    assert 'pytest==' in pyproject
    assert 'setuptools==' in pyproject
    req = (REPO / 'requirements-dev.txt').read_text(encoding='utf-8')
    assert 'pytest==' in req


def test_gitignore_covers_secrets():
    ignore = (REPO / '.gitignore').read_text(encoding='utf-8')
    for pattern in ('.env', '!.env.example', '*.pem', '*.key', 'id_rsa*'):
        assert pattern in ignore


def test_security_policy_and_dependabot_present():
    assert (REPO / 'SECURITY.md').is_file()
    dependabot = (REPO / '.github/dependabot.yml').read_text(
        encoding='utf-8')
    assert 'package-ecosystem: "pip"' in dependabot
    assert 'package-ecosystem: "github-actions"' in dependabot
