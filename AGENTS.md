# Instructions for coding agents

This is the only place to change these apps. Each app has source in `src/<app>/` and a store package in `homelab-<app>/`.

If the `umbrel-apps` skill is available, follow it: `~/.claude/skills/umbrel-apps/SKILL.md`. In every case:

1. This repository is public. Never add personal details, notes, passwords or keys. Use made-up test data.
2. Never test against a live vault. Use a temporary copy.
3. Raise the version, push to `main`, and wait for the GitHub build to pass.
4. Only then pin the new image digest in `homelab-<app>/docker-compose.yml` and raise the version in `umbrel-app.yml`.
5. The app is live only after it is updated from the umbrelOS App Store.
