# Security Policy

## Supported versions

Only the latest release (and the current `main` branch) receives
security fixes.

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub Security
Advisories ("Report a vulnerability" under this repository's
Security tab) instead of opening a public issue. Include the
version, your operating system, and steps to reproduce.

You can expect an acknowledgement within a week. Please do not
publish details until a fix is available.

## Notes for users

- Only run target lists from sources you trust: probing the listed
  hosts is this tool's function. Target count, file size, and total
  probes per run are capped, and only `http`/`https` URLs are
  accepted.
- Give the proxy password through the `NPP_PROXY_PASS` environment
  variable, not on the command line, and do not embed credentials
  in `--proxy`.
- Do not run the tool from an untrusted directory or with a
  poisoned `PATH`; `ping`/`curl` are resolved from trusted system
  directories only.
