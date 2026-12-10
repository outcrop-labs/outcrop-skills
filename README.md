# outcrop-skills

Agent skills maintained by Outcrop Labs, organized by harness.

## Structure

```text
harnesses/
└── antigravity-cli/
    └── omp-workers/      # Dispatch & orchestrate headless `omp` workers from Antigravity CLI
```

## Installing Antigravity CLI Skills

Symlink any skill under `harnesses/antigravity-cli/` into your global Antigravity skills directory (`~/.gemini/config/skills/`):

```bash
mkdir -p ~/.gemini/config/skills
ln -sfn "$(pwd)/harnesses/antigravity-cli/omp-workers" ~/.gemini/config/skills/omp-workers
```
