# Security policy

## Reporting a vulnerability

Please do not open a public issue for security problems. Report them privately through
GitHub: open the [Security tab](https://github.com/gaep90/sms-gateway/security) of the
repository and choose **Report a vulnerability**.

Include the version or commit, the configuration involved (without secrets), the steps to
reproduce, and the impact you observed. You will receive an answer as soon as possible.

## Supported versions

Security fixes are released on the `main` branch. Update to the latest version before reporting.

## Deployment recommendations

- Keep the HTTP service on `127.0.0.1` (the default) and publish it through a VPN or a reverse
  proxy with TLS. See [Exposing the API securely](docs/configuration.md#exposing-the-api-securely).
- Create one token per application and revoke the ones you no longer use
  (`smsgw token revoke <name>`).
- Keep the webhook secret in `SMSGW_RECEIVE_HEADERS`, never in the URL.
- Restrict access to the SQLite database: it contains message texts and OTP codes.
