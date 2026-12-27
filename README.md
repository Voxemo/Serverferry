<h1 align="center">Serverferry</h1>

<p align="center">
  <b>Run your Linux servers from the browser, over plain SSH.</b><br>
  Deploy Docker Compose services, roll back, manage containers and systemd services, read logs,<br>
  edit files, update git repositories and open a root terminal. Nothing to install on the servers.
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/badge/license-Apache%202.0-7a1f2e"></a>
  <img alt="Backend: Python 3.12, FastAPI, asyncssh" src="https://img.shields.io/badge/backend-FastAPI%20%2B%20asyncssh-444">
  <img alt="Frontend: Next.js, TypeScript" src="https://img.shields.io/badge/frontend-Next.js%20%2B%20TypeScript-444">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#what-it-does">What it does</a> ·
  <a href="#before-you-put-it-on-a-server">Security</a> ·
  <a href="docs/OPERATIONS.md">Run it on a server</a> ·
  <a href="docs/TECHNICAL.md">Technical guide</a>
</p>

<p align="center">
  ⭐ <b>If you like Serverferry, please give it a star.</b> It helps other people find it.
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/services-dark.png">
  <img alt="The services page: every service of a server with its tag, its status and the actions for it" src="docs/images/services-light.png">
</picture>

## Why

Without it, a small deploy means: connect to the VPN, SSH in, `sudo su`, find the folder, edit a tag in `.env`,
`docker compose pull`, `docker compose up -d`, and then watch the logs to see whether it really started.

Serverferry does those same steps from a web page. It checks that the tag exists first, shows the output live to everyone who is
connected to that server, waits until the container is really healthy, and can roll back.

![Changing a tag and deploying it: pick a tag, press Deploy, and follow it until it is healthy](docs/images/deploy.gif)

- **No agent.** It logs in over SSH with your own user and uses `sudo su`, `docker` and `systemctl`, as you would.
- **It says what is true.** `docker compose up -d` reports success for a container that crashes a second later. Serverferry looks again
  and tells you.
- **Your passwords are not stored.** SSH passwords, keys and one-time codes stay in memory while you are connected, and nowhere else.
- **You see it before it happens.** Changes to `.env`, to a file or to a repository are shown as a diff first.

## What it does

### Deploy and roll back

Every service with its tag and status. Pick a tag from your registry, save it or deploy it, for one service, several or all.
Only the characters of that value change in `.env`, and the old file is kept as a backup.

![Choosing a tag, with the exact line of .env that will change](docs/images/change-tag.png)

### See why it failed

Every deployment is kept with its output. Here a broken version was found, and rolled back with one click.

![The history page with a failed deployment, its output and the rollback](docs/images/failed-deploy.png)

### Edit files without breaking them

Browse, edit, upload, download, move, and delete into a trash. Before a file is saved, the program that uses it checks the new text:
nginx, sshd, sudo, Docker Compose and the Docker daemon. This typing mistake never reached the server:

![Saving nginx.conf: nginx found an unknown directive, so nothing was saved](docs/images/file-check.png)

### Update git repositories

Repositories are found by themselves. See what is new, pull, switch branch or tag, go back, commit and push. Files that were changed on the
server are never overwritten.

![Pulling two commits, with the files and lines that will change](docs/images/git-pull.png)

### Manage systemd services

What failed comes first, then your own services, then those of the operating system. Services that keep the server reachable, such as
ssh, cannot be stopped by accident.

![Systemd services, with the failed ones on top](docs/images/systemctl.png)

### Open a terminal

A root shell on the server, a shell inside a container, or `psql`. It survives a page reload, and can be searched and exported.

![A root terminal in the browser](docs/images/terminal.png)

### And also

- Live logs of containers and systemd services, with search over the whole log and export
- An admin panel: who connected and when, usage, your servers and their folders, settings
- SSH keys, passwords and one-time codes, also when `sudo` asks for a code
- A built-in user guide that explains every status and error, light and dark theme, and a layout that works on a phone

## Quick start

You need git and Docker with Compose.

1. Get the code:
   ```
   git clone https://github.com/Voxemo/Serverferry.git
   cd Serverferry
   ```
2. Copy `.env.example` to `.env`, and set `POSTGRES_PASSWORD` and `ADMIN_PASSWORD`.
3. Start it:
   ```
   docker compose up -d --build
   ```
4. Open <http://localhost:8801>.

### Try it without a server of your own

`lab/` starts four small Linux servers with sample services, and a private registry, on your PC. All pictures on this page were made with it.

```
docker compose -f lab/docker-compose.yml up -d --build
```

The first start takes a few minutes. Then connect to server `lab-password`, user `deploy`, password `deploy-lab-pass`, and try to deploy
`billing` with the tag `v1.5.0-broken`. More to try, such as one-time codes and lost connections, is in [lab/README.md](lab/README.md).

The lab's servers are privileged containers with public passwords. Run it on your own PC only.

## Before you put it on a server

> [!WARNING]
> **Keep Serverferry behind a VPN or in a private network. Never open it to the internet.**
> The app itself has no login for normal use: people log in to the *servers*, with their own SSH user. Whoever is connected is root on that
> server, exactly as with SSH and `sudo su`.

- Which servers it may contact is limited by `ALLOWED_HOSTS`, by default to private addresses.
- After 3 failed logins to a server it pauses, so that fail2ban does not ban your whole team.
- Names in the history are typed by the users. The SSH user and the IP address are the facts.
- It runs as one process on purpose, so it cannot be scaled to several copies.

[docs/OPERATIONS.md](docs/OPERATIONS.md) explains HTTPS, all settings, backups, what is stored where, and common problems.
[SECURITY.md](SECURITY.md) says how to report a vulnerability.

**Your servers need** SSH, a user that may run `sudo su`, and Docker with the Compose plugin for the Docker pages.
Tested in containers with Ubuntu, Debian, Rocky Linux, AlmaLinux, Fedora, Amazon Linux, openSUSE, Arch, Alpine and CentOS 7;
the [exact versions](docs/OPERATIONS.md#which-servers-it-works-with) are in the operations guide.

## How it works

```mermaid
flowchart LR
  B[Browser] -->|HTTP and WebSocket| C[Caddy<br>static pages, HTTPS]
  C -->|/api and /ws| F[FastAPI<br>one process]
  F --> P[(Postgres<br>history, settings)]
  F -->|SSH, then sudo su| S1[Server 1]
  F -->|SSH, then sudo su| S2[Server 2]
```

A deployment runs on the server itself, so it carries on when you close the laptop, lose the VPN or restart the app.
Serverferry picks it up again at the next login.

| Document | For |
|---|---|
| [docs/TECHNICAL.md](docs/TECHNICAL.md) | Understanding the code: how each part works, and why it was built that way |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | Running it for a team |
| [docs/contract.md](docs/contract.md) | Every API route and event |
| [lab/README.md](lab/README.md) | The test servers |
| [AGENTS.md](AGENTS.md) | The short briefing for AI assistants: commands, rules, where to look |

## Support the project

If Serverferry saves you time:

- ⭐ **Star this repository**, with the button at the top of the page.
- 💬 **Tell a colleague** who still deploys by hand over SSH.
- 🐛 **[Open an issue](https://github.com/Voxemo/Serverferry/issues)** when something does not work, or when you miss something.

## Contributing

Bug reports, ideas and changes are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) shows how to set it up and what to check.

## License

[Apache License 2.0](LICENSE)
