"""Browser tests only: the dashboard with a scripted model server. No model runs; see tests/v2/fake_stream.py."""
import sys
import time
from pathlib import Path

import uvicorn

sys.path.insert(0, str(Path(__file__).parents[2]))
from systemfactory.api import create_app  # noqa: E402
from systemfactory.config import Settings  # noqa: E402
from systemfactory.v2.resources.model_activity import Cells, Progress  # noqa: E402
from tests.v2.fake_stream import FakeStream  # noqa: E402
from tests.v2.m3 import loaded  # noqa: E402

REPLY = ["Use a set:\n\n", "```python\n", "seen = set()\n", "```\n\n", "It keeps ", "each value once. "] + ["More. "] * 40
if __name__ == "__main__":
    with FakeStream(REPLY, delay=0.05) as fake:
        app = create_app(Settings(data_dir=Path(sys.argv[2])), config=loaded(fake.url))
        models = app.state.models

        @app.post("/test/models")  # only in this test server: what a provider would report from M4.3 on
        def report(kind: str, item: dict) -> None:
            if kind == "model":
                models.observe("scripted", item["model"], item["state"], source="scripted provider", percent=item.get("percent"), detail=item.get("detail"))
            elif kind == "progress":
                models.progress(Progress(at=time.time(), provider="scripted", source="scripted provider", **item))
            else:
                models.cells(Cells(at=time.time(), provider="scripted", source="scripted engine", kind="experts", model=item["model"], activity=tuple(item["activity"])))

        uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning", timeout_graceful_shutdown=2)
