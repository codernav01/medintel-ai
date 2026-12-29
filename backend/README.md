# Backend

`app_v2.py` is the canonical FastAPI backend. Start it from the project root:

```bash
uvicorn backend.app_v2:app --host 127.0.0.1 --port 8000 --reload
```

The dashboard is served at `/`, health at `/health`, and interactive API documentation at `/docs`. See the root README for setup, deployment and limitations.
