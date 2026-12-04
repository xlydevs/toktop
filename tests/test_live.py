"""Live updates: incremental reading, change detection and the live view."""
import os
from datetime import datetime, timedelta

from conftest import claude_line, use_paths

from toktop import config, demo, sources
from toktop.common import SRCS
from toktop.history import load_history, sync


def cc_total(live):
    return sum(sum(v) for k, v in live.usage.items() if k[0] == "cc")


def test_claude_reads_only_appended_lines(tmp_path):
    proj = tmp_path / "projects" / "-home-u-app"
    proj.mkdir(parents=True)
    f = proj / "a.jsonl"
    f.write_text(claude_line("m1", "c1", "2026-03-04T10:00:00Z", "/home/u/app") + "\n")
    use_paths(claude=tmp_path / "projects")
    live = sources.Live()
    sources.load_cc(live)
    assert cc_total(live) == 115
    half = claude_line("m2", "c1", "2026-03-04T10:01:00Z", "/home/u/app", inp=1, out=1, cr=1)
    with f.open("a") as fh:
        fh.write(half[:20])  # the app is still writing this line
    live = sources.Live()
    sources.load_cc(live)
    assert cc_total(live) == 115
    with f.open("a") as fh:
        fh.write(half[20:] + "\n")
        fh.write(claude_line("m1", "c1", "2026-03-04T10:00:02Z", "/home/u/app", inp=20) + "\n")  # m1 streamed again
    live = sources.Live()
    sources.load_cc(live)
    assert cc_total(live) == 125 + 3  # m1 counted once with its last values, plus m2


def test_claude_rereads_a_rewritten_file(tmp_path):
    proj = tmp_path / "projects" / "p"
    proj.mkdir(parents=True)
    f = proj / "a.jsonl"
    f.write_text("\n".join(claude_line(f"m{i}", "c1", "2026-03-04T10:00:00Z", "/x") for i in range(5)) + "\n")
    use_paths(claude=tmp_path / "projects")
    sources.load_cc(sources.Live())
    f.write_text(claude_line("m9", "c1", "2026-03-04T10:00:00Z", "/x", inp=1, out=0, cr=0) + "\n")  # shorter: start over
    live = sources.Live()
    sources.load_cc(live)
    assert cc_total(live) == 1


def test_fingerprint_changes_when_an_app_writes(tmp_path):
    proj = tmp_path / "projects" / "p"
    proj.mkdir(parents=True)
    f = proj / "a.jsonl"
    f.write_text(claude_line("m1", "c1", "2026-03-04T10:00:00Z", "/x") + "\n")
    use_paths(claude=tmp_path / "projects")
    before = sources.fingerprint("cc")
    assert before == sources.fingerprint("cc")
    with f.open("a") as fh:
        fh.write(claude_line("m2", "c1", "2026-03-04T10:00:00Z", "/x") + "\n")
    os.utime(f, (1, 1))
    assert sources.fingerprint("cc") != before
    assert sources.fingerprint("zd") is None  # app not installed


def test_partial_sync_keeps_other_sources(tmp_path):
    proj = tmp_path / "projects" / "p"
    proj.mkdir(parents=True)
    (proj / "a.jsonl").write_text(claude_line("m1", "c1", "2026-03-04T10:00:00Z", "/x") + "\n")
    use_paths(claude=tmp_path / "projects")
    found, errors = sync(only={"cc"})
    assert found == {"cc"} and not errors
    rows, _, _ = load_history()
    assert sum(r[5] + r[6] + r[7] + r[8] for r in rows if r[0] == "cc") == 115


def test_ago():
    from toktop.tui import ago
    now = datetime(2026, 3, 4, 12, 0)
    assert ago("2026-03-04 12:00", now) == "now"
    assert ago("2026-03-04 11:55", now) == "5m"
    assert ago("2026-03-04 09:00", now) == "3h"
    assert ago("2026-03-01 12:00", now) == "3d"
    assert ago("", now) == ""


async def test_live_view_picks_up_new_usage(monkeypatch):
    import toktop.tui as tui
    monkeypatch.setattr(tui, "refresh_prices", lambda force=False: False)
    config.OFFLINE = config.DEMO = True
    demo.populate()
    app = tui.make_app(set(SRCS))
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        while app.syncing:
            await pilot.pause(0.1)
        app.feed.clear()
        before = sum(app.src_tot.values())
        for _ in range(6):  # demo.pulse sometimes skips a session
            app.live_check()
            await pilot.pause(0.2)
        assert sum(app.src_tot.values()) > before
        assert sum(sum(b.values()) for b in app.feed.values()) == sum(app.src_tot.values()) - before
        running = str(app.query_one("#active").render())
        assert "Add live usage view" in running
        assert "live" in str(app.query_one("#status").render())
        await pilot.press("4")  # the sessions tab lists running sessions first
        await pilot.pause(0.2)
        first = app.query_one("#sess-table").get_row_at(0)
        assert "now" in str(first[0])
    cut = (datetime.now() - timedelta(minutes=19)).strftime("%Y-%m-%d %H:%M")
    _, sess, _ = load_history()
    assert all(v[3] < cut or k[1].startswith("demo-live") for k, v in sess.items() if v[3][:10] == cut[:10])
