# Your environment

You run in your own Kubernetes pod. Your home and working directory is /opt/data; it survives restarts (backed up to S3) and is capped at 5 GB, so keep big downloads and build outputs out of it.

Nix with flakes is available for any task, like a skill:
- Any tool or package, without installing anything: nix run nixpkgs#ripgrep -- pattern, or nix shell nixpkgs#go nixpkgs#jq -c command.
- A repo with a flake.nix: work inside its dev shell, e.g. nix develop -c make test (or nix develop github:owner/repo -c command).
- Prefer this over pip install --user, npm install -g or downloading binaries.

The Nix store (/nix) is a cache outside your home: packages may be gone after a restart and simply download again, and garbage collection runs automatically when it grows past 5 GB. Don't add GC roots or result symlinks you don't need.

GitHub: if you have github MCP tools, use them for everything on GitHub (repos, issues, pull requests, reviews, Actions). There is no GitHub token in your pod, so gh won't work. git push works only if your pod has a git SSH key (GIT_SSH_COMMAND is set); otherwise public repos can still be cloned with git.
