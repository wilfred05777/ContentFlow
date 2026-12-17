import asyncio
import base64
from contextlib import asynccontextmanager
from uuid import uuid4

from batch_manager import JobBlocked
from download_manager import is_mp4


# One black 16x16 MPEG-4 frame generated locally with FFmpeg for offline tests.
DEMO_MP4 = base64.b64decode(
    "AAAAHGZ0eXBpc29tAAACAGlzb21pc28ybXA0MQAAAAhmcmVlAAAAGm1kYXQAAAGzABAHAAABthBgUYI9t+8AAAM/bW9vdgAA"
    "AGxtdmhkAAAAAAAAAAAAAAAAAAAD6AAAACgAAQAAAQAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAA"
    "AABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAgAAAmp0cmFrAAAAXHRraGQAAAADAAAAAAAAAAAAAAABAAAAAAAA"
    "ACgAAAAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAABAAAAAABAAAAAQAAAAAAAkZWR0cwAA"
    "ABxlbHN0AAAAAAAAAAEAAAAoAAAAAAABAAAAAAHibWRpYQAAACBtZGhkAAAAAAAAAAAAAAAAAAAyAAAAAgBVxAAAAAAALWhk"
    "bHIAAAAAAAAAAHZpZGUAAAAAAAAAAAAAAABWaWRlb0hhbmRsZXIAAAABjW1pbmYAAAAUdm1oZAAAAAEAAAAAAAAAAAAAACRk"
    "aW5mAAAAHGRyZWYAAAAAAAAAAQAAAAx1cmwgAAAAAQAAAU1zdGJsAAAA6XN0c2QAAAAAAAAAAQAAANltcDR2AAAAAAAAAAEA"
    "AAAAAAAAAAAAAAAAAAAAABAAEABIAAAASAAAAAAAAAABEkxhdmM2My4xLjEwMiBtcGVnNAAAAAAAAAAAAAAAAAAAGP//AAAA"
    "X2VzZHMAAAAAA4CAgE4AAQAEgICAQCARAAAAAAMNQAAADhAFgICALgAAAbABAAABtYkTAAABAAAAASAAxI2IAM0AhAIUYwAA"
    "AbJMYXZjNjMuMS4xMDIGgICAAQIAAAAQcGFzcAAAAAEAAAABAAAAFGJ0cnQAAAAAAAMNQAAADhAAAAAYc3R0cwAAAAAAAAAB"
    "AAAAAQAAAgAAAAAcc3RzYwAAAAAAAAABAAAAAQAAAAEAAAABAAAAFHN0c3oAAAAAAAAAEgAAAAEAAAAUc3RjbwAAAAAAAAAB"
    "AAAALAAAAGF1ZHRhAAAAWW1ldGEAAAAAAAAAIWhkbHIAAAAAAAAAAG1kaXJhcHBsAAAAAAAAAAAAAAAALGlsc3QAAAAkqXRv"
    "bwAAABxkYXRhAAAAAQAAAABMYXZmNjMuMS4xMDI="
)


def box(kind, payload):
    return (8 + len(payload)).to_bytes(4, "big") + kind + payload


class DemoPage:
    async def check_account(self, **_):
        pass

    async def prepare_create(self):
        pass

    async def create(self):
        return "demo://notebook/" + uuid4().hex

    async def open_existing(self, url):
        # Demo sessions simulate access without navigating to Google.
        pass

    async def open(self, url):
        if not url.startswith("demo://notebook/"):
            raise JobBlocked("The demo only resumes demo notebooks.")

    async def prepare_source(self, url):
        self.source = url

    async def submit_source(self):
        pass

    async def verify_source(self, url):
        return getattr(self, "source", url) == url

    async def rename(self, prefix):
        pass

    async def has_video(self):
        return False

    async def prepare_short(self, prompt):
        self.prompt = prompt

    async def submit_generation(self):
        pass

    async def wait_video(self, generating, gate):
        generating()
        await asyncio.sleep(.15)
        await gate.wait()
        return "Demo video"

    async def download(self, title, target):
        try:
            with target.open("xb") as file:
                file.write(DEMO_MP4)
        except FileExistsError:
            if target.is_symlink() or not target.is_file() or not is_mp4(target):
                raise JobBlocked("Demo filename already exists with different content.") from None


class DemoBrowser:
    @asynccontextmanager
    async def job_page(self):
        yield DemoPage()


@asynccontextmanager
async def demo_session(settings):
    yield DemoBrowser()
