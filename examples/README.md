# Examples

| file | what it does |
|---|---|
| `demo.sh` | Offline demo on the word-count fixture: compares the reference with a variant that has one planted divergence, then replays the regression suite it wrote against an equivalent implementation (passes) and against the variant (fails). Needs only Python 3.11 or later; nothing is installed. |
| `installed_printf.sh` | Compares the `printf` built into dash and into bash against the GNU coreutils program, whichever of them are installed. Writes reports, regression suites and the exact versions to `bench/results/installed`. |
| `installed/printf.spec.toml` | The spec file used by `installed_printf.sh`: the `printf` interface with example formats and arguments. |

```bash
sh examples/demo.sh
sh examples/installed_printf.sh
```

Both scripts run from any directory and exit with status 0 when everything behaved as
expected.
