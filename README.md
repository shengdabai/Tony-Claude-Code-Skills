# Tony-Claude-Code-Skills

Reusable Claude Code skills, agents, slash commands, and configuration examples for a local workbench. Browse or copy only the components you need. This is not a hosted service or a plugin marketplace.

## Start here

| What you want | Where to look |
| --- | --- |
| Browse skills | [skills/](skills/). Read the component's own `SKILL.md` first. Some top-level folders are upstream collections with their own internal layout. |
| Browse standalone agents and commands | [my-config/agents/](my-config/agents/) and [my-config/commands/](my-config/commands/). Vendored collections can contain additional agents and commands. |
| Review the local workstation installer | [install.sh](install.sh) and the preview commands below. [my-config/](my-config/) contains the configuration templates, including the [Claude instructions template](my-config/CLAUDE.md). |
| Set up an optional integration | [MCP server notes](mcp-servers/README.md) and [my-config/mcp-servers/](my-config/mcp-servers/). Check each integration's dependencies and data access separately. |
| Inspect CI or report a security issue | [CI workflow](.github/workflows/ci.yml), [installer tests](scripts/tests/test_install_dry_run.py), and [Security policy](SECURITY.md). |

## Quick Start

From the repository root, preview which files the Bash installer would use. Previewing does not modify your Claude profile, launch Claude Code, or authenticate with a service.

```bash
bash install.sh --help
bash install.sh --link --dry-run
bash install.sh --copy --dry-run
```

The installer targets `$HOME/.claude`. Before actually installing, back up the profile. If it already contains configuration you depend on, review the preview and select or merge the components manually rather than treating the installer as a safe update in place.

- `bash install.sh --link` links configuration groups and skill folders to this checkout. Changes to linked files in this checkout affect the installed profile. If a configuration group such as `rules/` already exists as a real directory, the link can be created inside it rather than replacing it.
- `bash install.sh --copy` copies files. It does not convert existing configuration symlinks to standalone copies. If you switch from `--link`, inspect and back up the destination first, then choose a fresh configuration directory or copy the files you want by hand. On macOS, the command can stop when a config link points to this checkout or overwrite files in another checkout when the link points there.
- The general `skills/` loop skips existing non-symlink destinations. OPC skills use a separate step that does not skip existing directories. On macOS, `--copy` can overwrite their `SKILL.md`, and `--link` can create a link inside the existing directory. If a name already exists, use a fresh destination or handle that skill by hand.
- The installer leaves an existing `CLAUDE.md` file in place. It covers rules, scripts, agents, commands, hooks, and output styles. It does not set up the status line, settings, or MCP credentials.
- Neither install mode builds or configures a model provider. Individual skills may require separate tools such as Node.js, Bun, Python, or Docker. Before enabling any hook or integration, review what it runs, what data it can see, and where it can send data.

## Verify without installing

With Bash and Python 3, run from the repository root:

```bash
bash -n install.sh
python3 -m unittest discover -s scripts/tests -p 'test_install_dry_run.py' -v
```

The fixture tests check preview and help against disposable home directories, including preservation of an existing `CLAUDE.md`. They do not install into your Claude profile or verify a live Claude Code or MCP session. The [CI workflow](.github/workflows/ci.yml) defines broader script, shell syntax, and selected component checks.

For an inventory of this checkout, inspect the Git tree rather than relying on a fixed count. Count direct `skills/<name>/SKILL.md` files separately from nested collections, and check the configuration's own `my-config/agents/` and `my-config/commands/` trees for standalone entries.

## Maintainer boundary

[tools/](tools/) contains local sync and generation utilities, not onboarding commands. The [README generator](tools/generate-readme.js) writes this file and uses an independent template. Review any regenerated README before publishing so it does not drop the installer and license guidance. Do not sync a private Claude profile or add live credentials, internal paths, or private data to examples, issues, or screenshots.

## License and attribution

The top-level [MIT License](LICENSE) covers `my-config/`, `install.sh`, and original tooling in this repository. Vendored directories can retain different terms. For example, [OPC methodology](opc-methodology/LICENSE) uses CC BY-NC-SA 4.0, and `skills/gstack/` ships its own license. Consult [NOTICE.md](NOTICE.md) and each component's own license before reuse.

Maintained by [Tony Sheng](https://github.com/shengdabai).
