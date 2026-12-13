# Annual photo calendar

Sort photo downloads into monthly folders to use for making a printed photo calendar. The year you enter simply acts as the folder name, usually this is the year that you're looking at, e.g. 2025.

## Set up on Windows

Use Python 3.12 or later. Run these commands in PowerShell:

```powershell
py -m venv .venv
pip install -r requirements.txt
```

## Add your downloads

Put your downloads in `raw` in the repository:

- **Google Takeout:** put all ZIP parts from the same export in `raw`. The script recognises the `Takeout/Google Photos` folder inside them and can match a photo to its JSON sidecar in a different ZIP part. For an extracted export, keep that folder structure. If your ZIP or extracted export has a different folder structure, put it in `raw/takeout` and keep photos and JSON sidecars in their original relative folders.
- **Shared Google Photos albums:** put the album ZIPs or extracted folders in `raw`. You can also put them in `raw/shared` to keep them together. A shared-album-only run needs no Takeout files or folders.

You can leave ZIPs zipped. The script reads the downloads in place and copies the selected photos without changing them.

## Sort a year

From the repository root, run:

```powershell
py calendar_photos.py 2025
```

Replace `2025` with the capture year you want. The results go into `output/2025`, with folders from `01 - January` through `12 - December`.

Open `report.csv` in the year folder to see each photo's status and any destination file. The report also lists skipped items, including byte-for-byte duplicates, videos and photos taken in other years. If two distinct images would have the same output filename, the script adds a number to one of the names.
