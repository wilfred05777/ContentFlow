from pathlib import Path
import re

import config
from records import format_sequence, sanitize_filename


def workspace_directory(directory: Path, *, create=False) -> Path:
    path = config.ROOT / directory
    if path.resolve() != path or path.is_symlink():
        raise ValueError("ContentFlow directories must not be redirected.")
    if path.exists() and not path.is_dir():
        raise ValueError(f"Expected a directory at {path}.")
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def initialize_directories():
    for directory in (config.FBE_OUTPUT_DIR, config.LOG_DIR, config.DATA_DIR):
        workspace_directory(directory, create=True)


def output_setting(value: str | Path) -> Path:
    path = Path(value)
    if (path.anchor or not path.parts or path.parts[0] != config.OUTPUT_DIR.name
            or any(part == ".." or sanitize_filename(part) != part for part in path.parts)):
        raise ValueError("Use a workspace-relative directory under output/.")
    return path


def output_root(*, live: bool) -> Path:
    return workspace_directory(config.OUTPUT_DIR if live else config.DEMO_OUTPUT_DIR)


def resolve_output(directory: str | Path, *, live: bool, create=False) -> Path:
    relative = output_setting(directory)
    if not live:
        relative = config.DEMO_OUTPUT_DIR.parent / relative
    return workspace_directory(relative, create=create)


def project_output(project, settings, *, live: bool, create=False) -> Path:
    directory = project["output_dir"] or output_setting(settings["output_dir"]) / project["prefix"]
    return resolve_output(directory, live=live, create=create)


def checked_output_file(path: Path, *, live: bool) -> Path:
    root = output_root(live=live)
    if (not path.is_absolute() or path == root or not path.is_relative_to(root)
            or path.resolve() != path or path.is_symlink() or path.suffix.lower() != ".mp4"):
        raise ValueError("The video path must be an MP4 within the configured output area.")
    return path


def fbe_video_path(sequence: str, title: str, directory: Path | None = None) -> Path:
    target = video_path(sequence, title, config.FBE_PREFIX,
                        directory if directory is not None else resolve_output(config.FBE_OUTPUT_DIR, live=True))
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def video_path(sequence: str, title: str, project: str, directory: Path) -> Path:
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Video title is required.")

    sequence = format_sequence(sequence)
    prefix = f"{sequence}-{project}-"
    numbered = re.compile(rf"^{sequence}\s*[-–—]\s*{re.escape(project)}\s*[-–—]\s*", re.I)
    title = title.strip()
    title = numbered.sub("", title, count=1)
    if not title:
        raise ValueError("Video title is required.")
    filename = sanitize_filename(prefix + title) + ".mp4"
    return directory / filename


def workflow_video_path(sequence, title, prefix, directory, template):
    if not template:
        return video_path(sequence, title, prefix, directory)
    fields = {"sequence": format_sequence(sequence), "prefix": prefix, "title": sanitize_filename(title)}
    tokens = re.findall(r"\{([a-z_]+)\}", template)
    literal = re.sub(r"\{[a-z_]+\}", "", template)
    if (not {"sequence", "title"} <= set(tokens) or not set(tokens) <= fields.keys()
            or re.search(r'[<>:"/\\|?*{}\x00-\x1f]', literal) or not template.lower().endswith(".mp4")):
        raise ValueError("Filename requires {sequence}, {title}, optional {prefix}, and an .mp4 suffix.")
    filename = sanitize_filename(re.sub(r"\{([a-z_]+)\}", lambda match: fields[match[1]], template))
    if len(filename) > 200:
        raise ValueError("The resolved video filename exceeds 200 characters.")
    return directory / filename
