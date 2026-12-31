# Cosette

Sort a messy folder one thing at a time, in your browser.

Pick any folder. Everything in it comes past on a conveyor belt, and you press a key to decide where it goes. Nothing moves until you say so at the end, and you can put it all back.

![A file on the belt, with the projects to send it to on the right](docs/screenshot.jpg)

## Start

Download the file for your computer from the [latest release](https://github.com/rooholamin/cosette/releases/latest). You do not need to install anything else.

**Windows:** download `cosette-windows.exe` and double-click it. The app is not signed, so Windows may warn you: choose **More info**, then **Run anyway**.

**Mac:** paste this in Terminal.

```bash
curl -L -o cosette "https://github.com/rooholamin/cosette/releases/latest/download/cosette-mac-$([ "$(uname -m)" = arm64 ] && echo apple-silicon || echo intel)" && chmod +x cosette && ./cosette
```

**Linux:** paste this in a terminal.

```bash
curl -L -o cosette https://github.com/rooholamin/cosette/releases/latest/download/cosette-linux && chmod +x cosette && ./cosette
```

**With Python 3.9 or newer, on any system:**

```bash
pipx run --spec git+https://github.com/rooholamin/cosette cosette
```

Your browser opens and asks which folder to sort. Keep the terminal window open while you sort.

## How it works

1. **Folders.** Send whole folders to a project, or open one and send only some of the things inside.
2. **Inside folders.** Go through the folders you placed. Every project can have its own sub projects.
3. **Loose files.** One at a time, or many at once.
4. **Duplicates.** Files with exactly the same contents are shown side by side, and you choose which to keep.

Then press **Review and move**.

| Key | What it does |
|---|---|
| A project's letter | Send it there |
| `N` | New project |
| `Space` | Skip for now |
| `X` | Delete (it goes to a `To delete` folder) |
| `M` | No project |
| `/` | Rename |
| `V` | See it bigger |
| `W` | See many at once |
| `Z` | Undo |

## Your files are safe

- **Nothing leaves your computer.** There is no account, no tracking, and it works without internet.
- **It never deletes anything.** Deleted things go to a `To delete` folder that you empty yourself. Sorted things go to a `Sorted` folder. Both are inside the folder you picked.
- **It never overwrites.** If a name is taken, the second file gets `(2)`.
- **You can undo the move**, from the page or with `cosette --undo <folder>`.
- It refuses to sort your whole home folder, system folders and app folders.

Your choices are saved in a `.cosette` folder inside the folder you sort. Small pictures are kept in `.cosette` in your home folder. You can delete both when you are done, but undo stops working without the first one.

## Good to know

- Previews of Office files, Photoshop files and iPhone photos (HEIC) need a Mac. On Windows and Linux you see pictures, videos, sound, PDFs, text, and what is inside zip files.
- Taking files out of a program or website can break it. Cosette tells you when a folder looks like one.

## Work on it

It is plain Python and one HTML page, with nothing to install.

```bash
python3 cosette                          # run it
python3 -m unittest discover -s tests    # test it
```

[MIT licence](LICENSE)
