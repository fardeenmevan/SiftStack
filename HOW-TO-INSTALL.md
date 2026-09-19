# SiftStack — offline bundle

Pulled from `DataSift-Ty-Personal/SiftStack` @ `main` on 2026-09-19.
Contains the **26 packages marked `current`** in `skills/manifest.json`
(24 standalone skills + 2 plugins). The two superseded `deep-prospecting`
versions are not included — `deep-prospecting-v5` replaces them.

## What's in here

```
skills/     24 skill folders, each with its own SKILL.md
plugins/    deal-analyzer, sift-operations (each bundles skills + slash commands)
sops/       3 standard operating procedures (markdown)
docs/setup/ GETTING-STARTED.md, no-api-playbook.md
install.py  the repo's own installer (stdlib only)
.env.skills.example   credential names the skills look for
```

## Installing on your machine

Unzip anywhere, then from inside the unzipped folder:

```bash
python3 install.py            # everything, from these local files
python3 install.py --list     # see the catalog first
python3 install.py --dry-run  # report what would change, write nothing
python3 install.py --doctor   # which skills work now, which need a key
```

Skills land in `~/.claude/skills/<name>/` and plugins in `~/.claude/plugins/`.
Use `--dest .claude/skills` instead if a skill should travel with a project repo
rather than follow your user account. Restart Claude Code afterward.

You can also skip the installer entirely — copy the folders under `skills/`
into `~/.claude/skills/` and the folders under `plugins/` into
`~/.claude/plugins/` by hand. Nothing here is compiled or generated.

## Credentials

Copy `.env.skills.example` to `.env` and fill in only the keys you want.
Every skill degrades rather than failing: a missing key skips that step, and
`install.py --doctor` prints the fallback route for each blocked skill.

## The catalog

**CRM** — account-blueprint, sift-sequences, sift-operations *(plugin)*

**Coaching & Performance** — closer-coach, cold-call-coach, kpi-engine,
lead-manager-coach

**Deal Analysis** — comp-package, deep-prospecting-v5, probate-property-finder,
real-estate-comping, rehab-estimator, deal-analyzer *(plugin)*

**Market Intelligence** — buyer-prospector, first-market-county-data,
sift-market-research

**Operations** — caller-reputation-monitor, candidate-intake,
contractor-call-sheet, phone-validator, playbook-creator, sequential-presets,
team-hiring, text-touch-builder, vendor-directory-builder

**Uncategorized** — dispo-deal-blast

## Slash commands the plugins add

`/analyze-deal` (deal-analyzer), and `/sift-presets`, `/sift-sequence`,
`/sift-workflow` (sift-operations).
