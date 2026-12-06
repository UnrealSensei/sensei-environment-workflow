# Environments

Each environment you build lives in its own folder here: `environments/<env-id>/`.

Start one by copying the template:

```bash
cp -r sensei/templates/environment environments/<env-id>
```

Then put the reference image at `environments/<env-id>/refs/reference.png` (or let the agent generate one) and fill in `brief.md`. Everything for that environment stays inside its folder, with relative paths, so the folder can be moved or shared on its own. See [../sensei/WORKFLOW.md](../sensei/WORKFLOW.md) and [../pipeline/PIPELINE.md](../sensei/pipeline/PIPELINE.md).
