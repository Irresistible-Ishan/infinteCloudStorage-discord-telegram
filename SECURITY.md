# Security Policy

## Supported versions

Security fixes are applied to the latest version on the `main` branch.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Report it privately
through GitHub's [private vulnerability reporting](https://github.com/Irresistible-Ishan/infinteCloudStorage-discord-telegram/security/advisories/new).

Include a short description, steps to reproduce, and the affected version or
commit. Do not include real bot tokens, passphrases, `config.json`,
`credentials.local.txt`, or decrypted user files.

## Sensitive local data

OrbitVault stores protected bot tokens and the encryption-key passphrase in the
local data folder (`%LOCALAPPDATA%\OrbitVault` by default). Treat that folder,
`credentials.local.txt`, and any exported files as private. Never commit them to
this repository; `.gitignore` already excludes the common local secret files.
