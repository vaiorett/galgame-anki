"""Qt 线程池非阻塞背景工作器（AnkiConnect、词典下载与导入）。"""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, Signal

from galgame_anki.core.dictionary import DictionaryEngine


class WorkerSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)
    progress = Signal(str, int)


class FunctionWorker(QRunnable):
    """通用背景工作器：执行任意同步函式并通过 Qt Signal 返回结果。"""

    def __init__(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            result = self.fn(*self.args, **self.kwargs)
            try:
                self.signals.finished.emit(result)
            except RuntimeError:
                pass
        except Exception as exc:
            try:
                self.signals.failed.emit(str(exc))
            except RuntimeError:
                pass


def _safe_emit(sig: Any, *args: Any) -> None:
    """避免窗口已关闭或 WorkerSignals 已被 Qt 回收时跨线程发送讯号抛出 RuntimeError。"""
    try:
        sig.emit(*args)
    except RuntimeError:
        pass


class DictDownloadWorker(QRunnable):
    """在背景下载并导入开源 Yomitan 词典，即时回报进度条。"""

    def __init__(self, dictionary: DictionaryEngine, catalog_id: str) -> None:
        super().__init__()
        self.dictionary = dictionary
        self.catalog_id = catalog_id
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            result = self.dictionary.download_and_import_free_dictionary(
                self.catalog_id,
                progress=lambda msg, pct: _safe_emit(self.signals.progress, msg, pct),
            )
            _safe_emit(self.signals.finished, result)
        except Exception as exc:
            _safe_emit(self.signals.failed, str(exc))


class DictBundleDownloadWorker(QRunnable):
    """在背景一键下载并导入全套 5 部黄金推荐词典。"""

    def __init__(self, dictionary: DictionaryEngine) -> None:
        super().__init__()
        self.dictionary = dictionary
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            results = self.dictionary.download_recommended_bundle(
                progress=lambda msg, pct: _safe_emit(self.signals.progress, msg, pct),
            )
            _safe_emit(self.signals.finished, results)
        except Exception as exc:
            _safe_emit(self.signals.failed, str(exc))


class DictImportWorker(QRunnable):
    """在背景导入本机 Yomitan .zip 词典，以线程安全 Signal 回报进度。"""

    def __init__(self, dictionary: DictionaryEngine, zip_path: Any) -> None:
        super().__init__()
        self.dictionary = dictionary
        self.zip_path = zip_path
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            result = self.dictionary.import_yomitan_zip(
                self.zip_path,
                progress=lambda msg, pct: _safe_emit(self.signals.progress, msg, pct),
            )
            _safe_emit(self.signals.finished, result)
        except Exception as exc:
            _safe_emit(self.signals.failed, str(exc))
