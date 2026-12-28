# endnote-web-sync

Keeps a copy of an EndNote Web library, with its PDF files and the layout of a desktop library, on a
Linux computer that cannot run the EndNote desktop program.

This project is independent, and the owner of the EndNote trademark has not reviewed or endorsed it.

## Set up

You need [pixi](https://pixi.sh), an EndNote account with access to EndNote Web, and a desktop with a
keyring. The programs `secret-tool` and `notify-send` have to be installed.

```bash
git clone https://github.com/collide2954/endnote-web-sync.git
cd endnote-web-sync
pixi run setup
```

Type the email and the password of your EndNote account. The setup saves the password in the keyring
of the desktop and copies the library to `~/Documents/EndNote`. `--output FOLDER` and `--name NAME`
select another place:

```bash
pixi run setup --output ~/Papers --name Thesis
```

The setup also works from a toolbox container. It then uses the keyring of the host.

The program goes to `~/.local/share/endnote-web-sync`, so this folder can move later. After a
change to the code, run the setup again.

| Path in the library folder | Content |
|:--|:--|
| `My EndNote Library.enl` | The references, in an SQLite database |
| `My EndNote Library.Data/PDF/` | The attached files, in one numbered folder each |
| `My EndNote Library.Data/sdb/sdb.eni` | A copy of the database, where EndNote keeps one |
| `My EndNote Library.library.json` | All fields as the web service sent them, with groups and tags |

## Use

| Command | Effect |
|:--|:--|
| `endnote-sync` | Syncs now |
| `endnote-sync missing` | Lists the references without a file, with links to their pages |
| `endnote-sync setup` | Saves a new password or another place |
| `endnote-sync setup --timer` | Also syncs every four hours without you |
| `endnote-sync --version` | Shows the version |
| `endnote-sync remove` | Removes the timer, the password and the program, and keeps the library |
| `journalctl --user -u endnote-web-sync` | Shows what the timer did |

The timer is off unless you ask for it. When it cannot sync without you, for example after a new
password, a notification says so. It stays quiet when the computer is offline.

A program can read the `.enl` file with any SQLite library. The table `refs` holds the references, and
`file_res` holds the path of each file below the PDF folder.

## Changes on each side

- Changes go one way, from EndNote Web to this computer. Your changes to the `.enl` file are lost
  at the next sync that writes it.
- A PDF that you edited here is never overwritten. When it changes in EndNote Web too, your version
  gets a new name that ends in `(edited here)`.
- A PDF that gets a new name in EndNote Web gets it here too, with your edits.
- A reference that you delete in EndNote Web leaves the `.enl` file, and its PDF stays in the folder.
- When more than half of the references are gone from EndNote Web, the sync stops and changes nothing.
  `endnote-sync --accept-removals` confirms the loss.

## Limits

- A PDF that changes in EndNote Web without a change of its size is not noticed.
- The EndNote license of December 2026 does not mention automated access. It bans reverse engineering,
  and an institutional license can have other terms. Read yours before you use this program.
- Groups, tags and text styles such as italics are only in the JSON file.
- References in the trash and libraries that other people share with you are left out.
- The `.enl` file has the two tables that open source readers use. EndNote has more tables, and the
  file was not tested with the desktop program.
- The web service is undocumented. The addresses and field names in
  `src/endnote_web/service.py` come from the EndNote Web page of 28 December 2026. When the page
  changes, the sync can stop with an error.

## Checks

The sync changes nothing when the number of references differs from the number that EndNote Web
reports. Each file must have the size that EndNote Web lists for it. The command names each file that
failed, and the next sync tries it again.

`pixi run check` runs the lint, the type check and the tests. The tests use invented references and no
network.

## Directory map

<!-- map -->
```
endnote-web-sync/
├── README.md              This file
├── LICENSE                Apache License 2.0
├── pixi.toml              Tools, tasks and the version
├── pixi.lock              Exact versions of every tool
├── pyproject.toml         The package, Ruff, basedpyright and pytest settings
├── .pre-commit-config.yaml  The checks before each commit
├── .gitignore             Keeps a copied library out of git
├── src/
│   └── endnote_web/
│       ├── __init__.py
│       ├── service.py     The sign-in, the queries and the downloads
│       ├── sync.py        Compares the references and the files, and gets what is new
│       ├── library.py     Writes the .enl file
│       ├── screen.py      What the command shows in a terminal
│       ├── desktop.py     The keyring, the timer, the notifications and the installation
│       └── cli.py         The command
└── tests/
    ├── fake.py            A stand-in for the web service
    ├── test_service.py
    ├── test_sync.py
    ├── test_library.py
    ├── test_screen.py
    ├── test_cli.py
    ├── test_desktop.py
    └── test_readme.py     Compares this map with the files
```
<!-- /map -->

## License

Apache License 2.0. See [LICENSE](LICENSE).
