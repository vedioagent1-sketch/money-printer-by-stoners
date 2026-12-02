from studio.pro import owner_media


def test_index_reuses_completed_shots(tmp_path, monkeypatch):
    import hashlib, json
    src = tmp_path / "footage"
    src.mkdir()
    path = src / "demo.mp4"
    path.write_bytes(b"demo")
    stat = path.stat()
    key = hashlib.sha256(f"siglip2-v1:{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}".encode()).hexdigest()
    cache = tmp_path / "cache"
    (cache / key).mkdir(parents=True)
    (cache / key / "shots.json").write_text(json.dumps([{"name":"shot.mp4","embedding":[1,0]}]))
    monkeypatch.setattr(owner_media, "_run", lambda *_: (_ for _ in ()).throw(AssertionError("rescanned")))
    assert owner_media.index(str(src), cache, "ffmpeg")[0][1] == [1,0]

