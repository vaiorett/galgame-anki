"""從播放器字幕到記憶卡的原聲、查詞與入門教材。"""
import base64
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from array import array
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from galgame_anki.adapters.mpv_bridge import MpvSubtitleBridge, MpvSubtitleEvent, _SocketEndpoint
from galgame_anki.adapters.window_pin import KWinOverlayPinner, build_kwin_pin_script
from galgame_anki.config import AppConfig
from galgame_anki.core.anki_templates import NOTE_FIELDS
from galgame_anki.core.grammar_engine import OfflineGrammarEngine
from galgame_anki.core.japanese_reference import get_reference_index
from galgame_anki.core.tokenizer import Token
from galgame_anki.core.word_usage import word_usage_html
from galgame_anki.ui.main_window import MainWindow


class TestMpvMiningAndBasics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        cfg = AppConfig(auto_launch_anki=False, ws_enabled=False, auto_sync_known_words=False,
                        clipboard_watch=False, capture_screenshot_on_mine=False, capture_audio_on_mine=False)
        with patch.object(MpvSubtitleBridge, "start"):
            window = MainWindow(cfg, load_demo=False)
        self.addCleanup(window.close)
        return window

    @unittest.skipUnless(shutil.which("ffmpeg"), "需要 FFmpeg")
    def test_selected_track_reaches_note_with_legacy_game_audio_off(self):
        window = self.window()
        self.assertTrue(window.config.mpv_audio_on_mine)
        notes, uploads, new_fields, failures = [], {}, [], []

        def rpc(action, **params):
            if action == "deckNames":
                return [window.config.deck_name]
            if action == "modelNames":
                return [window.config.note_type]
            if action == "modelFieldNames":
                return [field for field in NOTE_FIELDS if field != "WordUsage"]
            if action == "modelFieldAdd":
                new_fields.append(params["fieldName"])
            if action == "storeMediaFile":
                uploads[params["filename"]] = base64.b64decode(params["data"])
                return params["filename"]
            if action == "addNote":
                notes.append(params["note"]["fields"])
                return 1790000000000 + len(notes)

        with (tempfile.TemporaryDirectory() as tmp,
              patch.object(window.anki, "invoke", side_effect=rpc),
              patch.object(window, "_start_worker", side_effect=lambda worker: worker.run()),
              patch.object(window, "_on_mine_failed", side_effect=failures.append)):
            video = str(Path(tmp) / "兩條音軌.mkv")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=32x32:r=5:d=2",
                            "-f", "lavfi", "-i", "sine=frequency=330:duration=2",
                            "-f", "lavfi", "-i", "sine=frequency=880:duration=2",
                            "-map", "0:v", "-map", "1:a", "-map", "2:a",
                            "-c:v", "ffv1", "-c:a", "pcm_s16le", video], check=True)

            def mine(track):
                window._on_mpv_subtitle(MpvSubtitleEvent("手紙を書いた。", "測試影片", video, 0.4, 1.2, track))
                rec = window._current_record
                token = next(t for t in rec.tokenized.tokens if t.lemma == "書く")
                window._mine_record_token(rec, token, force_forge=False)

            mine(2)
            self.assertEqual(failures, [])
            self.assertEqual(new_fields, ["WordUsage"])
            self.assertIn("書かない", notes[0]["WordUsage"])
            self.assertIn("五段", notes[0]["WordUsage"])
            filename = next(iter(uploads))
            self.assertEqual(notes[0]["SentenceAudio"], f"[sound:{filename}]")
            raw = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "s16le",
                                  "-ar", "8000", "-ac", "1", "pipe:1"], input=uploads[filename],
                                 capture_output=True, check=True).stdout
            middle = array("h", raw)[2400:6400]
            self.assertEqual(len(middle), 4000)
            cycles = sum(x <= 0 < y for x, y in zip(middle, middle[1:]))
            self.assertAlmostEqual(cycles * 2, 880, delta=5)
            mine(8)
            self.assertEqual(len(notes), 1)
            self.assertIn("音轨", failures[-1])
            window.config.mpv_audio_on_mine = False
            mine(8)
            self.assertEqual(notes[-1]["SentenceAudio"], "")
            self.assertEqual(len(notes), 2)

    def test_repair_only_updates_one_matching_old_note(self):
        window = self.window()
        window._on_mpv_subtitle(MpvSubtitleEvent("手紙を書いた。", "第二話", "/media/02.mkv", 1, 2, 1))
        record = window._current_record
        token = next(t for t in record.tokenized.tokens if t.lemma == "書く")
        window._show_token_in_panel(token)
        record.audio_clip = (b"clip", "original.mp3")
        model = window.config.note_type
        fields = {"TargetWord": "書く", "Sentence": "手紙を【書いた】。", "SourceGame": "第二話",
                  "DefinitionBilingual": "寫了", "SentenceAudio": ""}
        def note(nid, **edits):
            return {"noteId": nid, "modelName": model,
                    "fields": {name: {"value": value} for name, value in (fields | edits).items()}}
        rows = [note(1, SourceGame="第一話"), note(2), note(3, Sentence="【書いた】。")]
        writes = []
        def rpc(action, **params):
            if action == "findNotes":
                return [n["noteId"] for n in rows]
            if action == "notesInfo":
                return rows
            if action == "storeMediaFile":
                return params["filename"]
            if action == "updateNoteFields":
                update = params["note"]
                writes.append(update["id"])
                for key, value in update["fields"].items():
                    rows[1]["fields"][key] = {"value": value}
            elif action not in ("notesInfo", "findNotes"):
                self.fail(f"未預期的 Anki 操作 {action}")
        with (patch.object(window.anki, "invoke", side_effect=rpc),
              patch.object(window.anki, "ensure_note_type") as ensure,
              patch.object(window, "_start_worker", side_effect=lambda w: w.run())):
            window._repair_current_note()
            self.assertEqual(writes, [2], window.statusBar().currentMessage())
            ensure.assert_called_once_with(model)
            self.assertEqual(rows[1]["fields"]["SentenceAudio"]["value"], "[sound:original.mp3]")
            self.assertIn("五段", rows[1]["fields"]["WordUsage"]["value"])
            window._repair_current_note()
            self.assertIn("已经有", window.statusBar().currentMessage())
            rows.append(note(4))
            window._repair_current_note()
            self.assertIn("多张", window.statusBar().currentMessage())
            self.assertEqual(writes, [2])

    def test_new_player_reuses_socket_while_old_connection_still_open(self):
        path = "/tmp/example-mpv.sock"
        bridge = MpvSubtitleBridge((path,))
        first = _SocketEndpoint(path, 1, 12, 100)
        second = _SocketEndpoint(path, 1, 13, 200)
        new_stat = SimpleNamespace(st_mode=stat.S_IFSOCK, st_dev=1, st_ino=13, st_mtime_ns=200)
        old, new = Mock(), Mock()
        titles, subtitles = [], []
        bridge.media_title_changed.connect(titles.append)
        bridge.subtitle_received.connect(subtitles.append)

        def msg(**kwargs):
            return (json.dumps(kwargs) + "\n").encode()

        old.recv.return_value = msg(event="property-change", name="media-title", data="舊片")
        with (patch.object(Path, "stat", return_value=new_stat),
              patch("galgame_anki.adapters.mpv_bridge.socket.socket", return_value=new),
              patch("galgame_anki.adapters.mpv_bridge.time.monotonic", side_effect=[0, 0, 1])):
            self.assertEqual(bridge._run_session(old, first), (new, second))
        old.close.assert_called_once()
        new.connect.assert_called_once_with(path)
        new.close.assert_not_called()
        text = "書いた。"
        props = ["0.4", "1.4", "new.mkv", "/media", "新片", "2", "", "", "", "", "", text]
        initially = msg(event="property-change", name="media-title", data="新片")
        initially += msg(event="property-change", name="sub-text", data=text)
        initially += msg(request_id=101, data="\x1f".join(props))
        props[5] = "1"
        changed = msg(event="property-change", name="aid", data=1) + msg(request_id=102, data="\x1f".join(props))
        new.recv.side_effect = [initially, changed, b""]
        bridge._run_session(new, second)
        self.assertEqual(titles, ["舊片", "新片"])
        self.assertEqual([ev.audio_stream_index for ev in subtitles], [2, 1])
        self.assertEqual(subtitles[-1].video_path, "/media/new.mkv")
        new.close.assert_called_once()

    def test_mpv_native_subtitles_always_restored_on_close_switch_capsule_and_image_track(self):
        # 1) 切換到新 mpv 播放器與呼叫 stop() 時，必須先把舊 mpv 的 sub-visibility 恢復為 True
        path = "/tmp/example-mpv-subvis.sock"
        bridge = MpvSubtitleBridge((path,))
        first = _SocketEndpoint(path, 1, 21, 100)
        second = _SocketEndpoint(path, 1, 22, 200)
        new_stat = SimpleNamespace(st_mode=stat.S_IFSOCK, st_dev=1, st_ino=22, st_mtime_ns=200)
        old, new = Mock(), Mock()
        sent_old: list[dict] = []
        old.sendall.side_effect = lambda raw: sent_old.append(json.loads(raw.decode()))

        def msg(**kwargs):
            return (json.dumps(kwargs) + "\n").encode()

        def _recv_and_hide(_size):
            bridge.set_native_subtitle_visible(False)
            return msg(event="property-change", name="media-title", data="舊片")

        old.recv.side_effect = _recv_and_hide
        with (patch.object(Path, "stat", return_value=new_stat),
              patch("galgame_anki.adapters.mpv_bridge.socket.socket", return_value=new),
              patch("galgame_anki.adapters.mpv_bridge.time.monotonic", side_effect=[0, 0, 1])):
            self.assertEqual(bridge._run_session(old, first), (new, second))
        cmds_old = [item["command"] for item in sent_old]
        self.assertIn(["set_property", "sub-visibility", False], cmds_old)
        self.assertEqual(cmds_old[-1], ["set_property", "sub-visibility", True])

        # 2) 切到圖片字幕（PGS/VobSub）時，即使覆蓋層開著也必須立刻恢復 mpv 原字幕；切換 sid 清除去重
        sent_new: list[dict] = []
        new.sendall.side_effect = lambda raw: sent_new.append(json.loads(raw.decode()))
        img_events: list[bool] = []
        bridge.subtitle_track_image_changed.connect(img_events.append)

        def _recv_image_seq():
            bridge.set_native_subtitle_visible(False)
            yield msg(event="property-change", name="current-tracks/sub/image", data=True)
            yield msg(event="property-change", name="sid", data=2)
            yield b""

        new.recv.side_effect = _recv_image_seq()
        bridge._run_session(new, second)
        self.assertEqual(img_events, [True])
        cmds_new = [item["command"] for item in sent_new]
        self.assertIn(["set_property", "sub-visibility", True], cmds_new)

        # 3) 主視窗與覆蓋層：覆蓋層開啟時隱藏、縮成無阻膠囊恢復、展開再隱藏、關閉主視窗必恢復
        window = self.window()
        fake_sock = Mock()
        sent_win: list[dict] = []
        fake_sock.sendall.side_effect = lambda raw: sent_win.append(json.loads(raw.decode()))
        window.mpv_bridge._active_sock = fake_sock
        window.mpv_bridge._connected = True

        window._toggle_overlay(True)
        self.app.processEvents()
        self.assertEqual(sent_win[-1]["command"], ["set_property", "sub-visibility", False])

        window.overlay.toggle_freeflow_mode()
        self.app.processEvents()
        self.assertEqual(sent_win[-1]["command"], ["set_property", "sub-visibility", True])

        window.overlay.toggle_freeflow_mode()
        self.app.processEvents()
        self.assertEqual(sent_win[-1]["command"], ["set_property", "sub-visibility", False])

        # 關閉 GalAnki 主視窗時，必須在斷開 mpv socket 之前把 sub-visibility 恢復為 True
        window._force_quit = True
        window.close()
        self.app.processEvents()
        vis_cmds = [c["command"] for c in sent_win if c["command"][:2] == ["set_property", "sub-visibility"]]
        self.assertEqual(vis_cmds[-1], ["set_property", "sub-visibility", True])

        # 4) MediaBridgeDialog 一鍵寫入 mpv.conf 絕不寫入 sub-visibility=no
        from galgame_anki.ui.media_bridge_dialog import MediaBridgeDialog
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "mpv.conf"
            conf.write_text("# GalAnki\ninput-ipc-server=/tmp/galanki-mpv.sock\nsub-visibility=no\n", encoding="utf-8")
            with patch("galgame_anki.adapters.mpv_bridge.detect_mpv_backend",
                       return_value={"installed": True, "mode": "flatpak", "label": "Flatpak", "cmd": ["mpv"], "config_paths": [conf]}):
                dlg = MediaBridgeDialog(AppConfig(), MpvSubtitleBridge())
                self.addCleanup(dlg.deleteLater)
                dlg._setup_mpv_conf()
            cleaned = conf.read_text(encoding="utf-8")
            self.assertIn("input-ipc-server=/tmp/galanki-mpv.sock", cleaned)
            self.assertNotIn("sub-visibility=no", cleaned)

    def test_overlay_remembers_compositor_coordinates_and_size(self):
        window = self.window()
        overlay = window.overlay
        engine = QJSEngine()
        stub = """
            var windowMock = {caption:'GalAnki 覆盖层', frameGeometry:{x:0,y:0,width:550,height:100},
                interactiveMoveResizeFinished:{connect:function(f){windowMock.finish=f;}}};
            var workspace={windowList:function(){return [windowMock];}};
            var calls=[];
            function callDBus() {calls.push(Array.from(arguments));}
        """
        result = engine.evaluate(stub + build_kwin_pin_script(position_service="org.example") + """
            windowMock.frameGeometry.x=120; windowMock.frameGeometry.y=220; windowMock.finish();
            windowMock.caption='其他視窗'; windowMock.finish();
            JSON.stringify(calls);
        """)
        self.assertFalse(result.isError(), result.toString())
        calls = json.loads(result.toString())
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][-3:], ["rememberPosition", "120", "220"])
        saved = []
        overlay.state_saved.connect(saved.append)
        with (patch.object(QGuiApplication, "platformName", return_value="wayland"),
              patch.object(KWinOverlayPinner, "reports_position", new_callable=PropertyMock, return_value=True)):
            overlay.restore_saved_state(-1, -1, 550, 100, False, True, True)
            self.assertGreater(overlay._last_valid_pos[1], 0)
            overlay._pinner.rememberPosition(*calls[0][-2:])
            self.assertEqual([saved[-1][key] for key in ("x","y","width","height")], [120,220,550,100])
            overlay.restore_saved_state(**saved[-1])
            self.assertEqual(overlay._initial_saved_geom, (120,220,550,100))

    def test_beginner_sources_and_forms(self):
        index = get_reference_index(OfflineGrammarEngine())
        self.assertIn("first-godan", [key for key, row in index.find("五段")])
        self.assertEqual(len(index.topics["first-godan"].rows), 5)
        self.assertEqual(index.topics["first-godan"].before, "first-verb")
        for lemma, verb_type, pos, expected in [
            ("書く","五段","","書けなかった"), ("食べる","一段","","食べさせられる"),
            ("する","","","しない"), ("来る","","","来ない"),
            ("いい","","形容詞","よかった"), ("きれい","","形容動詞","きれいだった"),
            ("猫","","名詞","猫じゃなかった")]:
            with self.subTest(lemma=lemma):
                token = Token(lemma, lemma, "", 0, len(lemma), verb_type=verb_type, part_of_speech=pos)
                self.assertIn(expected, word_usage_html(token))
