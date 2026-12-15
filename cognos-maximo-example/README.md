# Cognos Analytics for Maximo on Cloud Pak for Data — protection with Kasten

Protect a **Cognos Analytics** instance of Cloud Pak for Data (IBM Software Hub), the reporting
engine that Maximo Manage uses, together with its **content store**: the Db2 database where Cognos
keeps every report, dashboard, package, folder, schedule and data source.

Two blueprints work together:

- a **new, light blueprint** bound to the Cognos instance (`CAServiceInstance`): IBM's precheck and
  a `sync` before the snapshot, a clean shutdown before a restore and a start after it;
- the **Db2u blueprint of [maximo-example](../maximo-example/manage/db2u/)**, reused unchanged, for
  the content store: an online `db2 backup` to the backup volume that Kasten snapshots.

New to Cognos? Start with the [minimal tutorial](5.2/minimal-tutorial.md): what Cognos is, how it
fits into CP4D, what it does for Maximo, and where it stores what.

## Pick the folder for your version

| CP4D / IBM Software Hub | Cognos Analytics | Maximo | Folder | OpenShift | Kasten |
|---|---|---|---|---|---|
| 5.2.0 | 28.0.0 | MAS 9.2 | [5.2/](5.2/) | 4.21.22 (ARO) | 9.0.12 |

A folder is a **record of what was validated** on that version. If your version is not listed,
start from the nearest folder and re-run the validation (Steps 2–5 of [AGENTS.md](../AGENTS.md))
before you rely on it.

## Shared across versions

| File | Purpose |
|---|---|
| [cognos-maximo.pptx](cognos-maximo.pptx) | Concept deck, built from [ppt-tools/deck.py](ppt-tools/deck.py) |

> **This is an example, not a product.** It encodes the layout, the versions, the storage classes
> and the namespaces of one test installation. Copy it, adapt it to your installation, and validate
> it there. See the ownership disclaimer in the [repository README](../README.md).
