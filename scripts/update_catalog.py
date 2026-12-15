"""Build a snapshot using the assistant's standalone feed adapters."""
import argparse
import asyncio
import importlib
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
library = importlib.import_module(ROOT.name + ".library")


async def publish(destination):
    with TemporaryDirectory() as folder:
        source = library.CatalogStore(Path(folder) / "staging.json")
        message = await source.refresh()
        if source.last_error:
            raise SystemExit(message)
        library.atomic_save(destination, source.data)
        print(message)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=library.BUNDLED_PATH, type=Path)
    asyncio.run(publish(parser.parse_args().output))
