"""Copy Google Photos downloads into folders for a photo calendar."""

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import date, datetime
from itertools import count
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from zipfile import BadZipFile, ZipFile

from PIL import ExifTags, Image
from pillow_heif import register_heif_opener

register_heif_opener()


MONTHS = (
    "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December",
)
PHOTOS = {
    ".avif", ".bmp", ".dng", ".gif", ".heic", ".heif", ".jfif", ".jpe",
    ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp",
}
VIDEOS = {
    ".3g2", ".3gp", ".avi", ".m2ts", ".m4v", ".mkv", ".mov", ".mp4",
    ".mp", ".mpeg", ".mpg", ".mts", ".webm", ".wmv",
}
REVIEW = "Needs review"


@dataclass(frozen=True)
class InputFile:
    name: str
    source: str
    folder: tuple[str, ...]  # used to match a photo to its JSON sidecar
    path: Path
    archive: ZipFile | None = None
    member: str | None = None

    def open(self) -> BinaryIO:
        if self.archive is not None:
            return self.archive.open(self.member)
        return self.path.open("rb")


def sidecar_folder(parts: tuple[str, ...]) -> tuple[str, ...]:
    # Takeout ZIP parts repeat the folders under "Google Photos", so a photo's
    # sidecar can be in a different part.
    lowered = [part.casefold() for part in parts]
    if "google photos" in lowered:
        return parts[lowered.index("google photos") + 1:-1]
    return parts[:-1]


def input_files(raw: Path, archives: ExitStack) -> Iterator[InputFile]:
    for path in sorted(raw.rglob("*")):
        if not path.is_file() or path.name.startswith("."):
            continue
        relative = path.relative_to(raw).as_posix()
        if path.suffix.casefold() != ".zip":
            parts = PurePosixPath(relative).parts
            yield InputFile(path.name, relative, sidecar_folder(parts), path)
            continue
        try:
            archive = archives.enter_context(ZipFile(path))
        except BadZipFile as error:
            raise ValueError(f"Cannot open {relative} as a ZIP file.") from error
        for member in archive.namelist():
            parts = PurePosixPath(member).parts
            if not member.endswith("/") and not parts[-1].startswith("."):
                yield InputFile(parts[-1], f"{relative}!{member}", sidecar_folder(parts),
                                path, archive, member)


def takeout_date(item: InputFile) -> date | None:
    try:
        with item.open() as source:
            timestamp = json.load(source)["photoTakenTime"]["timestamp"]
        # Local time, so a photo taken just after midnight lands on the right day.
        return datetime.fromtimestamp(int(timestamp)).date()
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def sidecar_names(name: str) -> list[str]:
    # Takeout uses both the original JSON naming and supplemental metadata names.
    stems = [name, f"{name}.supplemental-metadata"]
    numbered = re.fullmatch(r"(.+)(\(\d+\))(\.[^.]+)", name)
    if numbered:
        stem, number, extension = numbered.groups()
        stems += [f"{stem}{extension}{number}", f"{stem}{extension}.supplemental-metadata{number}"]
    # Takeout sometimes cuts the name before appending .json.
    return [f"{stem}.json" for stem in stems + [stem[:46] for stem in stems]]


def exif_date(item: InputFile) -> date | None:
    try:
        with item.open() as source, Image.open(source) as image:
            exif = image.getexif()
            tag = ExifTags.Base.DateTimeOriginal
            value = exif.get_ifd(ExifTags.IFD.Exif).get(tag, exif.get(tag))
        return datetime.strptime(value.strip(" \x00"), "%Y:%m:%d %H:%M:%S").date()
    # DecompressionBombError covers very high resolution photos, e.g. 200MP phone shots.
    except (OSError, SyntaxError, ValueError, TypeError, AttributeError,
            Image.DecompressionBombError):
        return None


def capture_date(copies: list[InputFile], sidecars: dict) -> tuple[date | None, str]:
    # EXIF is in local time and belongs to the photo itself, so try it first.
    captured = exif_date(copies[0])
    if captured is not None:
        return captured, "EXIF"
    for item in copies:
        for name in sidecar_names(item.name):
            captured = sidecars.get((item.folder, name))
            if captured is not None:
                return captured, "Takeout"
    return None, ""


def copy_photo(item: InputFile, folder: Path) -> Path:
    stem, extension = os.path.splitext(item.name)
    for index in count(1):
        destination = folder / (item.name if index == 1 else f"{stem}_{index}{extension}")
        try:
            output = destination.open("xb")
        except FileExistsError:
            continue
        with output, item.open() as source:
            shutil.copyfileobj(source, output)
        return destination


def organise(raw: Path, target: Path, year: int) -> Counter:
    if target.exists() and any(target.iterdir()):
        raise ValueError(
            f"{target} already contains results. "
            "Move or rename it before rerunning to keep your existing files."
        )
    photos = defaultdict(list)
    sidecars = {}
    skipped = []
    with ExitStack() as archives:
        for item in input_files(raw, archives):
            extension = Path(item.name).suffix.casefold()
            if extension in PHOTOS:
                with item.open() as source:
                    digest = hashlib.file_digest(source, "sha256").hexdigest()
                photos[digest].append(item)
            elif extension == ".json":
                captured = takeout_date(item)
                if captured is not None:
                    sidecars[item.folder, item.name] = captured
            else:
                status = "skipped_video" if extension in VIDEOS else "skipped_unsupported"
                skipped.append((item, status))

        if not photos and not skipped:
            raise ValueError(f"No downloads found in {raw}. See the README for where to put them.")

        month_folders = [target / f"{month:02} - {name}" for month, name in enumerate(MONTHS, 1)]
        for folder in month_folders:
            folder.mkdir(parents=True, exist_ok=True)

        totals = Counter()
        with (target / "report.csv").open("w", encoding="utf-8-sig", newline="") as report:
            writer = csv.writer(report)
            writer.writerow(["source", "status", "capture_date", "date_source", "output", "detail"])
            for item, status in skipped:
                writer.writerow([item.source, status, "", "", "", ""])
                totals[status] += 1

            for copies in photos.values():
                item = copies[0]
                captured, date_source = capture_date(copies, sidecars)
                output = ""
                detail = ""
                if captured is None:
                    status = "needs_review"
                    detail = "No readable capture date."
                    folder = target / REVIEW
                    folder.mkdir(exist_ok=True)
                    output = copy_photo(item, folder).relative_to(target).as_posix()
                elif captured.year == year:
                    status = "copied"
                    output = copy_photo(item, month_folders[captured.month - 1]).relative_to(target).as_posix()
                else:
                    status = "skipped_out_of_year"

                writer.writerow([item.source, status, captured, date_source, output, detail])
                totals[status] += 1
                for duplicate in copies[1:]:
                    writer.writerow([
                        duplicate.source, "skipped_duplicate", captured, date_source,
                        output, f"Same bytes as {item.source}",
                    ])
                    totals["skipped_duplicate"] += 1
    return totals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("year", type=int, help="Year the photos were taken")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent
    target = root / "output" / str(args.year)
    try:
        totals = organise(root / "raw", target, args.year)
    except (OSError, ValueError, BadZipFile) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(f"Results in {target}")
    for status, total in sorted(totals.items()):
        print(f"{status.replace('_', ' ').capitalize()}: {total}")
    print("See report.csv for details.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
