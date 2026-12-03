# Run Python on AGC with the E2B SDK

[简体中文](README_zh.md)

Create one Cube sandbox through OpenKruise Agents, run a Python calculation, check its output, and delete the sandbox. The script uses the original E2B Python SDK.

## Prerequisites

- `uv` and Python 3.12–3.14.
- A prepared OpenKruise Agents deployment on AGC. For a new environment, see the [administrator guide](install.md).
- A tenant-scoped E2B API key and access to the Code Interpreter template named by your administrator. Running the example uses cluster compute.

## Configure and run

From this directory:

```sh
make setup
cp -n .env.example .env
```

Fill in the parameters provided by your administrator. Keep your real key in the local `.env` or process environment.

| Variable | Value |
| --- | --- |
| `E2B_API_URL` | Manager API base URL for create and delete |
| `E2B_SANDBOX_URL` | Gateway base URL for Python execution |
| `E2B_API_KEY` | Tenant-scoped API key |
| `AGC_E2B_TEMPLATE` | Cube Code Interpreter template ID |

Use HTTPS endpoints. HTTP is accepted for a local loopback tunnel.

```sh
make run
```

A successful run prints a run ID and sandbox ID, followed by `Python result = 55` and the deletion result. The command exits with a nonzero status if creation, calculation, or cleanup fails.

To explore how a Python context preserves variables across calls, run `make notebook` and execute [the notebook](cookbook.ipynb) in order. Its executable cell creates and cleans up its own sandbox.

## Cleanup and troubleshooting

The script requests deletion of its sandbox even when the calculation fails. It gives the sandbox a 300-second lifetime. If the terminal stops before cleanup, or the create or delete result is unknown, give the administrator the run ID, time, template, and any sandbox ID shown. Ask them to check whether a sandbox still exists before retrying.

| Where it stops | What to check |
| --- | --- |
| Configuration | Confirm all four settings are present and the two URLs point to the correct services. |
| Create | Check key scope, template ID, available Cube capacity, and whether the node can pull the template images. |
| Python execution | Check the data URL, gateway routing, and whether the manager returns a valid traffic token. |
| Delete | Check the sandbox ID in the manager and wait for its compute resource to disappear. |

See [validation.md](validation.md) for the versions and environment checked.
