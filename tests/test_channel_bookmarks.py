"""Tests for YouTube Channel Bookmarks (storage, resolver, and API endpoints).
Hermetic — no live network calls.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.ingest import youtube as yt_ingest


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "APP_TOKEN", "")
    monkeypatch.delenv("SPECTRE_PERSONAL", raising=False)
    for d in (config.UPLOAD_DIR, config.OUTPUT_DIR, config.WORK_DIR):
        d.mkdir(parents=True, exist_ok=True)
    storage.init_db()
    yield


@pytest.fixture()
def client():
    from app.web import app
    c = TestClient(app)
    yield c
    c.cookies.clear()


# ---- 1. URL Normalization --------------------------------------------------

def test_normalize_channel_url():
    assert yt_ingest.normalize_channel_url("@AlexHormozi") == "https://www.youtube.com/@AlexHormozi/videos"
    assert yt_ingest.normalize_channel_url("AlexHormozi") == "https://www.youtube.com/@AlexHormozi/videos"
    assert yt_ingest.normalize_channel_url("UCUyDOdBWhC1MCxEjC46d-zw") == "https://www.youtube.com/channel/UCUyDOdBWhC1MCxEjC46d-zw/videos"
    assert yt_ingest.normalize_channel_url("https://www.youtube.com/@AlexHormozi") == "https://www.youtube.com/@AlexHormozi/videos"
    assert yt_ingest.normalize_channel_url("https://www.youtube.com/@AlexHormozi/videos") == "https://www.youtube.com/@AlexHormozi/videos"
    assert yt_ingest.normalize_channel_url("https://www.youtube.com/@AlexHormozi?si=123#frag") == "https://www.youtube.com/@AlexHormozi/videos"

    with pytest.raises(ValueError):
        yt_ingest.normalize_channel_url("")


# ---- 2. Storage CRUD -------------------------------------------------------

def test_storage_channel_bookmarks_crud():
    assert storage.list_channel_bookmarks() == []

    ch1 = {
        "id": "UC123",
        "title": "Channel One",
        "url": "https://youtube.com/channel/UC123",
        "avatar": "https://example.com/avatar.jpg",
        "subscriber_count": 500000,
        "videos": [
            {"id": "v1", "title": "Vid 1", "url": "https://youtube.com/watch?v=v1", "thumbnail": "t1.jpg", "duration_str": "10:00"}
        ]
    }
    saved = storage.save_channel_bookmark(ch1)
    assert saved["id"] == "UC123"
    assert saved["title"] == "Channel One"
    assert "created_at" in saved
    assert "updated_at" in saved

    all_ch = storage.list_channel_bookmarks()
    assert len(all_ch) == 1
    assert all_ch[0]["id"] == "UC123"

    retrieved = storage.get_channel_bookmark("UC123")
    assert retrieved is not None
    assert retrieved["title"] == "Channel One"

    # Update
    ch1_updated = dict(ch1)
    ch1_updated["title"] = "Channel One (Renamed)"
    storage.save_channel_bookmark(ch1_updated)
    up = storage.get_channel_bookmark("UC123")
    assert up is not None and up["title"] == "Channel One (Renamed)"

    # Delete
    assert storage.delete_channel_bookmark("UC123") is True
    assert storage.delete_channel_bookmark("UC123") is False
    assert storage.list_channel_bookmarks() == []


# ---- 3. API Endpoints ------------------------------------------------------

MOCK_CHANNEL_DATA = {
    "id": "UC_TEST",
    "title": "Alex Hormozi",
    "url": "https://www.youtube.com/channel/UC_TEST",
    "avatar": "https://example.com/avatar.jpg",
    "subscriber_count": 4000000,
    "videos": [
        {
            "id": "vid123",
            "title": "How to make $10k",
            "url": "https://www.youtube.com/watch?v=vid123",
            "thumbnail": "https://example.com/thumb.jpg",
            "duration": 600,
            "duration_str": "10:00",
        }
    ]
}


def test_api_channels_crud(client):
    # Initial empty list
    res = client.get("/api/channels")
    assert res.status_code == 200
    assert res.json() == {"channels": []}

    # Add channel with mock
    with patch("app.ingest.youtube.fetch_channel_info", return_value=MOCK_CHANNEL_DATA):
        res = client.post("/api/channels", json={"url": "@AlexHormozi"})
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["channel"]["id"] == "UC_TEST"
        assert data["channel"]["title"] == "Alex Hormozi"
        assert len(data["channel"]["videos"]) == 1

    # Get list now has 1
    res = client.get("/api/channels")
    assert res.status_code == 200
    assert len(res.json()["channels"]) == 1

    # Refresh channel
    with patch("app.ingest.youtube.fetch_channel_info", return_value=MOCK_CHANNEL_DATA):
        res = client.post("/api/channels/UC_TEST/refresh")
        assert res.status_code == 200
        assert res.json()["ok"] is True

    # Refresh not found
    res = client.post("/api/channels/NON_EXISTENT/refresh")
    assert res.status_code == 404

    # Delete channel
    res = client.delete("/api/channels/UC_TEST")
    assert res.status_code == 200
    assert res.json() == {"deleted": True}

    # Delete again -> 404
    res = client.delete("/api/channels/UC_TEST")
    assert res.status_code == 404


def test_api_channels_validation(client):
    res = client.post("/api/channels", json={})
    assert res.status_code == 400
    assert "wajib diisi" in res.text

    res = client.post("/api/channels", json={"url": "   "})
    assert res.status_code == 400

    with patch("app.ingest.youtube.fetch_channel_info", side_effect=Exception("Network error")):
        res = client.post("/api/channels", json={"url": "@Broken"})
        assert res.status_code == 400
        assert "Gagal memuat channel" in res.text


# ---- 4. Search Channels ----------------------------------------------------

MOCK_SEARCH_RESULTS = [
    {
        "id": "UC_SEARCH_1",
        "title": "Deddy Corbuzier",
        "url": "https://www.youtube.com/channel/UC_SEARCH_1",
        "avatar": "https://yt3.ggpht.com/avatar1.jpg",
    },
    {
        "id": "UC_SEARCH_2",
        "title": "Azka Corbuzier",
        "url": "https://www.youtube.com/channel/UC_SEARCH_2",
        "avatar": "https://yt3.ggpht.com/avatar2.jpg",
    },
]


def test_search_youtube_channels_mocked():
    with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
        mock_instance = MagicMock()
        mock_instance.extract_info.return_value = {
            "entries": [
                {
                    "id": "UC_SEARCH_1",
                    "title": "Deddy Corbuzier - Videos",
                    "url": "https://www.youtube.com/channel/UC_SEARCH_1",
                    "thumbnails": [{"url": "//yt3.ggpht.com/avatar1.jpg"}],
                }
            ]
        }
        mock_ydl_cls.return_value.__enter__.return_value = mock_instance

        results = yt_ingest.search_youtube_channels("deddy corbuzier")
        assert len(results) == 1
        assert results[0]["id"] == "UC_SEARCH_1"
        assert results[0]["title"] == "Deddy Corbuzier"
        assert results[0]["avatar"] == "https://yt3.ggpht.com/avatar1.jpg"

    # Empty query
    assert yt_ingest.search_youtube_channels("") == []


def test_api_channels_search(client):
    # Empty query
    res = client.get("/api/channels/search")
    assert res.status_code == 200
    assert res.json() == {"results": []}

    res = client.get("/api/channels/search?q=")
    assert res.status_code == 200
    assert res.json() == {"results": []}

    # Search with query
    with patch("app.ingest.youtube.search_youtube_channels", return_value=MOCK_SEARCH_RESULTS):
        res = client.get("/api/channels/search?q=corbuzier")
        assert res.status_code == 200
        data = res.json()
        assert "results" in data
        assert len(data["results"]) == 2
        assert data["results"][0]["title"] == "Deddy Corbuzier"

    # Error handling
    with patch("app.ingest.youtube.search_youtube_channels", side_effect=Exception("Timeout")):
        res = client.get("/api/channels/search?q=fail")
        assert res.status_code == 502
        assert "Gagal mencari channel" in res.text


def test_fetch_channel_info_search_fallback():
    # If a search term is given with spaces, it searches and resolves
    with patch("app.ingest.youtube.search_youtube_channels", return_value=[{"id": "UC_FOUND", "url": "https://www.youtube.com/channel/UC_FOUND"}]), \
         patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
        mock_instance = MagicMock()
        mock_instance.extract_info.return_value = {
            "id": "UC_FOUND",
            "title": "Deddy Corbuzier",
            "entries": []
        }
        mock_ydl_cls.return_value.__enter__.return_value = mock_instance

        info = yt_ingest.fetch_channel_info("deddy corbuzier")
        assert info["id"] == "UC_FOUND"
        assert info["title"] == "Deddy Corbuzier"


# ---- 5. Free-form Video Search ---------------------------------------------


def test_search_youtube_videos_mocked():
    assert yt_ingest.search_youtube_videos("") == []

    with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
        mock_instance = MagicMock()
        mock_instance.extract_info.return_value = {
            "entries": [
                {
                    "id": "vid_abc123",
                    "title": "Podcast Mindset Deep Dive",
                    "channel": "Naval Podcast",
                    "channel_url": "https://www.youtube.com/@NavalPodcast",
                    "duration": 1532,
                    "view_count": 245000,
                    "thumbnails": [{"url": "//i.ytimg.com/vi/vid_abc123/hqdefault.jpg"}],
                },
                {
                    "id": "vid_long",
                    "title": "AI Industrial Revolution",
                    "uploader": "Lex Clips",
                    "url": "https://www.youtube.com/watch?v=vid_long",
                    "duration": 4205,
                },
            ]
        }
        mock_ydl_cls.return_value.__enter__.return_value = mock_instance

        results = yt_ingest.search_youtube_videos("podcast mindset", max_results=8)
        assert len(results) == 2
        assert results[0]["id"] == "vid_abc123"
        assert results[0]["url"] == "https://www.youtube.com/watch?v=vid_abc123"
        assert results[0]["thumbnail"] == "https://i.ytimg.com/vi/vid_abc123/hqdefault.jpg"
        assert results[0]["duration_str"] == "25:32"
        assert results[0]["channel"] == "Naval Podcast"
        assert results[0]["view_count"] == 245000
        assert results[1]["duration_str"] == "1:10:05"
        assert results[1]["channel"] == "Lex Clips"
        assert results[1]["thumbnail"] == "https://i.ytimg.com/vi/vid_long/hqdefault.jpg"


def test_api_youtube_video_search(client):
    res_empty = client.get("/api/youtube/search")
    assert res_empty.status_code == 200
    assert res_empty.json() == {"query": "", "results": []}

    mock_videos = [
        {
            "id": "v1",
            "title": "Money & Mindset",
            "url": "https://www.youtube.com/watch?v=v1",
            "thumbnail": "https://i.ytimg.com/vi/v1/hqdefault.jpg",
            "channel": "Naval",
            "channel_url": "",
            "duration": 1200,
            "duration_str": "20:00",
            "view_count": 50000,
        }
    ]
    with patch("app.ingest.youtube.search_youtube_videos", return_value=mock_videos) as mock_fn:
        res = client.get("/api/youtube/search?q=mindset&limit=6")
        assert res.status_code == 200
        data = res.json()
        assert data["query"] == "mindset"
        assert len(data["results"]) == 1
        assert data["results"][0]["title"] == "Money & Mindset"
        mock_fn.assert_called_once_with("mindset", max_results=6)

    with patch("app.ingest.youtube.search_youtube_videos", side_effect=Exception("Rate limited")):
        res_err = client.get("/api/youtube/search?q=fail")
        assert res_err.status_code == 502
        assert "Gagal mencari video YouTube" in res_err.text

