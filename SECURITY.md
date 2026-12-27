# Security

Serverferry runs commands as root on servers, so security reports matter a lot here.

## Reporting a vulnerability

Please **do not open a public issue**. Use **Security → Report a vulnerability** on this repository's GitHub page. Only the maintainers can read
it. Say what an attacker could do and how to repeat it. Leave out real addresses and passwords.

Fixes go into the latest version only.

## What it protects against, and what it does not

It is made for a team that already has SSH access to its servers, behind a VPN or in a private network. **Do not open it to the internet.**

| Protected | How |
|---|---|
| Login secrets | SSH, sudo and database passwords, SSH keys and one-time codes are only in memory, never in the database, logs or answers |
| Other websites using your browser | Origin and Host checks, strict cookies, a Content-Security-Policy |
| Other users of the app | A connection belongs to one browser. Others get "not found" |
| Commands hidden in input | Strict patterns, then shell quoting, for every value |
| Reaching other machines | Only servers in `ALLOWED_HOSTS` or in the admin's list |
| Links swapped by a local user while root writes | Files are written through an opened folder that was checked |

By design, and not a vulnerability:

- Whoever is connected is root on that server and can read everything there, `.env` files included.
- Everyone who can open the page can try to log in to an allowed server.
- Names in the history are typed by the users. The SSH user and the IP address are the facts.
- Passwords are in the memory of the backend while someone is connected. Root on the machine that runs Serverferry can read them.

The details are in [docs/TECHNICAL.md](docs/TECHNICAL.md#13-security).
