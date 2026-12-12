import re
from dataclasses import dataclass
from urllib.parse import urlsplit


def format_sequence(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+", value.strip()):
        raise ValueError("Sequence must contain ASCII digits.")
    return value.strip().zfill(2)


def sanitize_filename(name: str) -> str:
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(". ")
    clean = clean or "_"
    device = clean.split(".", 1)[0].rstrip().upper()
    if re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³]", device):
        clean = "_" + clean
    return clean


@dataclass(frozen=True)
class TestRecord:
    project_prefix: str
    sequence: str
    blog_keyword: str
    blog_url: str
    prompt: str

    def __post_init__(self):
        format_sequence(self.sequence)
        if not isinstance(self.project_prefix, str) or not re.fullmatch(r"[A-Z0-9]+", self.project_prefix):
            raise ValueError("Project prefix must contain uppercase ASCII letters or digits.")
        if not isinstance(self.blog_url, str) or not self.blog_url or any(c.isspace() for c in self.blog_url):
            raise ValueError("Blog URL must be an HTTP or HTTPS address.")
        try:
            url = urlsplit(self.blog_url)
            if url.scheme in {"http", "https"} and url.hostname and url.username is None:
                _ = url.port
            else:
                raise ValueError
        except ValueError:
            raise ValueError("Blog URL must be an HTTP or HTTPS address.") from None
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise ValueError("Prompt is required.")
