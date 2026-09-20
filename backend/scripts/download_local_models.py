from huggingface_hub import snapshot_download

from app.core.config import get_settings


def main() -> None:
    settings = get_settings()
    settings.model_cache_dir.mkdir(parents=True, exist_ok=True)
    for repo_id in (settings.whisper_model, settings.feedback_model):
        print(f"Downloading {repo_id}...")
        snapshot_download(repo_id=repo_id, cache_dir=settings.model_cache_dir)
        print(f"Ready: {repo_id}")


if __name__ == "__main__":
    main()
