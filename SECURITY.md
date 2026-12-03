# Security Policy

## Supported Versions

Security fixes are applied to the latest `main` branch. Please ensure you are running an up-to-date build before reporting an issue.

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues, pull requests, or discussions.

Instead, report vulnerabilities privately via one of the following channels:

1. **GitHub Security Advisories (preferred):** Open a private vulnerability report from the repository's **Security → Advisories → Report a vulnerability** page.
2. **Direct maintainer contact:** If Security Advisories are unavailable, contact the repository maintainer privately via the email listed in the Git commit history.

Please include as much of the following as possible:

- A clear description of the vulnerability and its potential impact.
- Step-by-step reproduction instructions or a minimal proof of concept.
- Affected components (server API, Python SDK, web dashboard, Docker setup) and commit/version.
- Any suggested mitigation or patch, if known.

## Response Timeline

- **Acknowledgement:** Within 3 business days.
- **Triage & assessment:** Within 7 business days.
- **Fix & disclosure:** Coordinated with the reporter once a fix is verified and released.

## Security Hygiene Notes for Self-Hosters

- Always set a strong random `SECRET_KEY` in production (`ENVIRONMENT=production` rejects the default secret).
- Scope production SDK API keys to `["ingest"]` when read/write access is not needed.
- Serve the application behind TLS (HTTPS) and restrict `CORS_ORIGINS` to your exact frontend origin.
