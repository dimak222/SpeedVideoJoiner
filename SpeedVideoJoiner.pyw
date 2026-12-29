#-------------------------------------------------------------------------------
# Author:      dimak222
#
# Created:     29.04.2026
# Copyright:   (c) dimak222 2026
# Licence:     No
#-------------------------------------------------------------------------------

title = "SpeedVideoJoiner"
ver = "v26.12.0"

#------------------------------Импорт модулей-----------------------------------

import os
import sys
import subprocess
import tempfile
import re
import time
import signal
import glob
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

import send2trash

from updater import start_update_check # импортируем модуль обновления

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QLineEdit, QFileDialog, QProgressBar,
    QDoubleSpinBox, QSpinBox, QMessageBox, QTextEdit, QGroupBox,
    QComboBox, QSizePolicy, QListWidget, QAbstractItemView, QCheckBox,
    QRadioButton, QButtonGroup, QDateTimeEdit
)
from PyQt6.QtCore import QThread, pyqtSignal, QObject, Qt, QSettings, QTimer, QEvent, QDate, QTime, QDateTime
from PyQt6.QtGui import QFont, QColor, QDragEnterEvent, QDropEvent, QKeyEvent, QIcon

# ---------- Общие функции приложения: обновление, запуск, сообщения -----------
class Application:
    """Общие функции приложения: обновление, запуск, сообщения."""

    @staticmethod
    def restart_program(new_exe_path):
        """Запускает новый исполняемый файл и завершает текущий процесс."""
        Application.launch_new_version(new_exe_path)
        QTimer.singleShot(500, lambda: QApplication.quit())

    @staticmethod
    def launch_new_version(exe_path):
        """Запускает переданный EXE-файл с очищенным окружением (без _MEI путей)."""
        env = {}
        for key in ('SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'TEMP', 'TMP', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'HOMEDRIVE', 'HOMEPATH', 'PROGRAMDATA'):
            if key in os.environ:
                env[key] = os.environ[key]
        path = os.environ.get('PATH', '')
        clean_path = [p for p in path.split(os.pathsep) if '_MEI' not in p]
        env['PATH'] = os.pathsep.join(clean_path)

        subprocess.Popen(
            [exe_path],
            env=env,
            creationflags=subprocess.DETACHED_PROCESS,
            close_fds=True
        )

    @staticmethod
    def cleanup_old_backup():
        """Удаляет предыдущий .old файл, оставшийся после обновления."""
        old_path = sys.argv[0] + ".old"
        if not os.path.exists(old_path):
            return
        try:
            send2trash.send2trash(old_path)
        except Exception:
            try:
                os.remove(old_path)
            except Exception:
                pass

    @staticmethod
    def cleanup_new_exe():
        """Удаляет временный _new.exe файл, оставшийся после неудачного обновления."""
        if not Application.is_exe():
            return
        current_exe = sys.argv[0]
        dir_name = os.path.dirname(current_exe)
        new_exe_path = os.path.join(dir_name, f"{title}_new.exe")
        if os.path.exists(new_exe_path):
            try:
                send2trash.send2trash(new_exe_path)
            except Exception:
                try:
                    os.remove(new_exe_path)
                except Exception:
                    pass

    @staticmethod
    def is_exe():
        """Проверяет, является ли текущий исполняемый файл .exe."""
        target = os.path.abspath(sys.argv[0])
        return os.path.splitext(target)[1].lower() == '.exe'

    @staticmethod
    def message(text="Ошибка!", timeout=4, parent=None):
        """
        Показывает модальное окно с предупреждением.
        text – произвольный текст сообщения.
        Если timeout > 0, окно автоматически закроется через указанное число секунд.
        parent – родительский виджет (можно None).
        """
        msg = QMessageBox(parent)
        msg.setWindowTitle(f"{title} {ver}")
        msg.setText(text)
        msg.setIcon(QMessageBox.Icon.Critical)
        if os.path.exists(icon_path):
            msg.setWindowIcon(QIcon(icon_path))
        if timeout > 0:
            QTimer.singleShot(timeout * 1000, msg.close)
        msg.setWindowFlags(msg.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        msg.exec()

# ----------------- Вспомогательные функции для работы с видео -----------------
class VideoTools:
    """Вспомогательные функции для работы с видео."""

    @staticmethod
    def get_video_info(filepath):
        """Возвращает (длительность, is_valid) одним вызовом ffprobe."""
        try:
            result = subprocess.run(
                ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                 '-of', 'default=noprint_wrappers=1:nokey=1', filepath],
                capture_output=True, text=True, timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            if result.returncode == 0 and result.stdout.strip():
                return float(result.stdout.strip()), True
            else:
                return 0.0, False
        except Exception:
            return 0.0, False

    @staticmethod
    def repair_video(input_path, output_path):
        """
        Пытается восстановить видеофайл несколькими способами:
        1. Агрессивное перекопирование с игнорированием ошибок.
        2. Переупаковка в Matroska (mkv) и обратно в mp4.
        Возвращает True, если удалось, иначе False.
        """
        # Способ 1: агрессивное копирование
        cmd1 = [
            'ffmpeg', '-y',
            '-fflags', '+genpts+igndts+discardcorrupt',
            '-err_detect', 'ignore_err',
            '-i', input_path,
            '-c', 'copy',
            '-max_interleave_delta', '0',
            '-avoid_negative_ts', 'make_zero',
            output_path
        ]
        try:
            subprocess.run(cmd1, capture_output=True, text=True, timeout=30,
                           creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            # Проверим, что файл создался и не пустой
            if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
                return True
        except Exception:
            pass

        # Способ 2: переупаковка в MKV и обратно (иногда помогает при повреждённом mp4)
        tmp_mkv = output_path + ".tmp.mkv"
        cmd2 = [
            'ffmpeg', '-y',
            '-fflags', '+genpts+igndts+discardcorrupt',
            '-err_detect', 'ignore_err',
            '-i', input_path,
            '-c', 'copy',
            '-f', 'matroska',
            tmp_mkv
        ]
        try:
            subprocess.run(cmd2, capture_output=True, text=True, timeout=30,
                           creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            if os.path.exists(tmp_mkv) and os.path.getsize(tmp_mkv) > 0:
                # Конвертируем MKV обратно в MP4
                subprocess.run([
                    'ffmpeg', '-y',
                    '-i', tmp_mkv,
                    '-c', 'copy',
                    output_path
                ], capture_output=True, text=True, timeout=30,
                   creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
                os.unlink(tmp_mkv)
                if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
                    return True
        except Exception:
            if os.path.exists(tmp_mkv):
                os.unlink(tmp_mkv)

        return False

    @staticmethod
    def check_encoder_support(codec_name):
        try:
            result = subprocess.run(
                ['ffmpeg', '-encoders'], capture_output=True, text=True, timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            return codec_name in result.stdout
        except Exception:
            return False

    @staticmethod
    def is_spherical_mp4(filepath):
        """Проверяет, содержит ли MP4‑файл сферические side‑data (Spherical Mapping)."""
        try:
            result = subprocess.run(
                ['ffprobe', '-v', 'error', '-show_entries', 'stream_side_data',
                 '-of', 'json', filepath],
                capture_output=True, text=True, timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            return 'Spherical Mapping' in result.stdout
        except Exception:
            return False

    @staticmethod
    def get_mp4box_path():
        """Возвращает путь к mp4box.exe или None."""
        path = shutil.which("mp4box")
        if path:
            return path
        for p in [r"C:\Program Files\GPAC\mp4box.exe", r"C:\GPAC\mp4box.exe"]:
            if os.path.exists(p):
                return p
        return None

    @staticmethod
    def _build_concat_args(list_path, output_file, speed, include_audio):
        """
        Собирает аргументы для ffmpeg в режиме копирования (без перекодировки видео).
        Поддерживает ускорение через -itsscale и фильтр atempo для аудио.
        """
        args = ['ffmpeg', '-y']
        if speed != 1.0:
            args += ['-itsscale', str(1.0 / speed)]
        args += ['-f', 'concat', '-safe', '0', '-i', list_path]
        args += ['-c:v', 'copy']
        if include_audio:
            if speed != 1.0:
                # При ускорении аудио перекодируем в AAC с фильтром atempo
                args += ['-c:a', 'aac']
                atempo_chain = []
                s = speed
                while s > 2.0:
                    atempo_chain.append('atempo=2.0')
                    s /= 2.0
                while s < 0.5:
                    atempo_chain.append('atempo=0.5')
                    s /= 0.5
                if s != 1.0:
                    atempo_chain.append(f'atempo={s}')
                filter_audio = ','.join(atempo_chain)
                args += ['-filter:a', filter_audio]
            else:
                # Без ускорения копируем аудио
                args += ['-c:a', 'copy']
        else:
            args += ['-an']
        # Убрано дублирование -y, он уже есть в начале
        args.append(output_file)
        return args

    @staticmethod
    def _build_encode_args(list_path, output_file, speed, target_fps, vcodec, quality, preset, include_audio):
        """
        Собирает аргументы для ffmpeg с перекодировкой видео и аудио.
        Применяет фильтры setpts (видео) и atempo (аудио, если включено),
        только если скорость отличается от 1.0.
        """
        args = ['ffmpeg', '-y']
        args += ['-f', 'concat', '-safe', '0', '-i', list_path]

        audio_filter_parts = []
        if include_audio:
            s = speed
            while s > 2.0:
                audio_filter_parts.append('atempo=2.0')
                s /= 2.0
            while s < 0.5:
                audio_filter_parts.append('atempo=0.5')
                s /= 0.5
            if s != 1.0:
                audio_filter_parts.append(f'atempo={s}')

        # Применяем фильтры только если скорость != 1.0
        if speed != 1.0:
            video_filter = f"setpts={1/speed}*PTS"
            if audio_filter_parts:
                audio_filter = ','.join(audio_filter_parts)
                args += ['-filter_complex', f'[0:v]{video_filter}[v];[0:a]{audio_filter}[a]']
                args += ['-map', '[v]', '-map', '[a]']
            else:
                args += ['-filter:v', video_filter, '-map', '0:v']
                if include_audio:
                    args += ['-map', '0:a']
        else:
            # Скорость 1.0 – просто маппим потоки без фильтров
            args += ['-map', '0:v']
            if include_audio:
                args += ['-map', '0:a']

        # Кодек видео
        args += ['-c:v', vcodec]
        if vcodec == 'av1_nvenc':
            args += ['-rc', 'vbr', '-cq', str(quality), '-b:v', '0']
        else:
            args += ['-rc', 'vbr', '-cq', str(quality), '-preset', preset]

        # Целевой FPS
        args += ['-r', str(target_fps)]

        # Аудиокодек
        if include_audio:
            args += ['-c:a', 'aac']
        else:
            args += ['-an']

        args.append(output_file)
        return args

    @staticmethod
    def get_args_for_ffmpeg(list_path, output_file, speed, target_fps, vcodec, quality, preset,
                            include_audio=True, encoding_enabled=True):
        """
        Основной метод – выбирает нужную стратегию и возвращает список аргументов.
        """
        if not encoding_enabled:
            return VideoTools._build_concat_args(list_path, output_file, speed, include_audio)
        else:
            return VideoTools._build_encode_args(list_path, output_file, speed, target_fps,
                                                 vcodec, quality, preset, include_audio)

# ----------------- Поток обработки -----------------
class EncodeWorker(QObject):
    progress = pyqtSignal(float)
    progress_verify = pyqtSignal(int, int)   # новый сигнал: (готово, всего)
    status = pyqtSignal(str)
    finished = pyqtSignal(bool, str)
    log = pyqtSignal(str, bool)
    eta_update = pyqtSignal(str)
    progress_collect = pyqtSignal(int)
    update_last_number = pyqtSignal(str)
    update_last_number_file = pyqtSignal(str)

    def __init__(self, sources, output_file, speed, target_fps, vcodec, quality, preset, include_audio=True, encoding_enabled=True,
                 sort_mode=0, last_number="", end_number=""):
        super().__init__()
        self.sources = sources
        self.output_file = output_file
        self.speed = speed
        self.target_fps = target_fps
        self.vcodec = vcodec
        self.quality = quality
        self.preset = preset
        self.include_audio = include_audio
        self.encoding_enabled = encoding_enabled
        self.sort_mode = sort_mode
        self.last_number_str = last_number
        self.end_number_str = end_number
        self._is_canceled = False
        self._process = None
        self._start_time = None
        self._error_lines = []
        self._temp_files_to_clean = []

    @staticmethod
    def extract_last_number(filename_no_ext: str) -> int:
        numbers = re.findall(r'\d+', filename_no_ext)
        if numbers:
            return int(numbers[-1])
        return -1

    @staticmethod
    def extract_last_number_str(filename_no_ext: str) -> str:
        """Возвращает последнюю группу цифр как строку (с ведущими нулями) или ''."""
        numbers = re.findall(r'\d+', filename_no_ext)
        if numbers:
            return numbers[-1]
        return ""

    def cancel(self):
        self._is_canceled = True
        # Сигналы сброса прогресса

        if self._process and self._process.poll() is None:
            # Пытаемся мягко завершить
            try:
                if self._process.stdin and not self._process.stdin.closed:
                    self._process.stdin.write('q\n')
                    self._process.stdin.flush()
            except Exception:
                pass
            # Ждём до 3 секунд
            try:
                self._process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                # Если не завершился, шлём более жёсткий сигнал
                try:
                    if sys.platform == 'win32':
                        self._process.send_signal(signal.CTRL_BREAK_EVENT)
                    else:
                        self._process.send_signal(signal.SIGINT)
                    self._process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._process.terminate()
                    try:
                        self._process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self._process.kill()
                        self._process.wait()

    # ----------------- Форматирование времени -----------------
    @staticmethod
    def format_duration(seconds: float) -> str:
        if seconds < 0:
            seconds = 0
        total_secs = int(seconds)
        hours, remainder = divmod(total_secs, 3600)
        minutes, secs = divmod(remainder, 60)

        parts = []
        if hours > 0:
            parts.append(f"{hours} ч")

        if minutes > 0 or hours > 0:
            parts.append(f"{minutes} мин")

        if total_secs < 300 or not parts:
            parts.append(f"{secs} сек")

        return " ".join(parts)

    def run(self):

        self._start_time = time.time()
        self._last_eta_str = None

        try:
            # 1. Сбор файлов
            self.status.emit("Сбор видеофайлов...")
            raw_files = []
            first_ext = None
            extensions = {'.mp4', '.ts', '.mov', '.avi', '.mkv', '.lrf', '.osv'}

            # Подготовка чисел для фильтрации по номеру
            last_num = 0
            end_num = None
            sort_by_number = (self.sort_mode == 1)
            if sort_by_number and (self.last_number_str or self.end_number_str):
                try:
                    last_num = int(self.last_number_str) if self.last_number_str else 0
                except ValueError:
                    last_num = 0
                try:
                    end_num = int(self.end_number_str) if self.end_number_str else None
                except ValueError:
                    end_num = None

            # Вспомогательная функция извлечения номера (для сортировки и фильтрации)
            def extract_num(path):
                name = os.path.splitext(os.path.basename(path))[0]
                num = self.extract_last_number(name)
                return num if num != -1 else -1

            for source in self.sources:
                if self._is_canceled:
                    self.finished.emit(False, "Отменено!")
                    return

                if os.path.isdir(source):
                    all_paths = list(glob.iglob(os.path.join(source, '**', '*'), recursive=True))

                    # Если сортировка по номеру - идём с конца что бы быстрее показать найденые файлы
                    if sort_by_number:
                        all_paths = reversed(all_paths)

                    for full_path in all_paths:
                        if self._is_canceled:
                            self.finished.emit(False, "Отменено!")
                            return
                        if not os.path.isfile(full_path):
                            continue
                        ext = os.path.splitext(full_path)[1].lower()
                        if ext not in extensions:
                            continue
                        if first_ext is not None and ext != first_ext:
                            continue
                        full_path = os.path.normpath(full_path)

                        # Фильтрация по номеру прямо здесь
                        if sort_by_number and (last_num > 0 or end_num is not None):
                            num = extract_num(full_path)
                            if last_num > 0 and num <= last_num:
                                continue
                            if end_num is not None and num > end_num:
                                continue

                        if full_path not in raw_files:
                            raw_files.append(full_path)
                            if first_ext is None:
                                first_ext = ext
                            self.progress_collect.emit(len(raw_files))

                elif os.path.isfile(source):
                    full_path = os.path.normpath(source)
                    ext = os.path.splitext(full_path)[1].lower()
                    if ext not in extensions:
                        continue
                    if first_ext is not None and ext != first_ext:
                        continue

                    # Фильтрация по номеру для одиночных файлов
                    if sort_by_number and (last_num > 0 or end_num is not None):
                        num = extract_num(full_path)
                        if last_num > 0 and num <= last_num:
                            continue
                        if end_num is not None and num > end_num:
                            continue

                    if full_path not in raw_files:
                        raw_files.append(full_path)
                        if first_ext is None:
                            first_ext = ext
                        self.progress_collect.emit(len(raw_files))

            if raw_files:
                self.progress_collect.emit(len(raw_files))

            if self._is_canceled:
                self.finished.emit(False, "Отменено!")
                return

            if not raw_files:
                self.finished.emit(False, "Не найдено ни одного видеофайла.")
                return

            # --- Сортировка (без повторной фильтрации) ---
            if sort_by_number:
                # Сортируем по возрастанию номера (файлы без номера – в начале)
                raw_files.sort(key=lambda p: (extract_num(p), p))
            else:
                raw_files.sort()

            # === Проверка, все ли файлы 360° MP4 ===
            all_360 = all(
                os.path.splitext(f)[1].lower() == '.mp4' and VideoTools.is_spherical_mp4(f)
                for f in raw_files
            )

            # Создаём выходную папку, если она не существует
            out_dir = os.path.dirname(self.output_file)
            if out_dir and not os.path.exists(out_dir):
                try:
                    os.makedirs(out_dir, exist_ok=True)
                    self.log.emit(f"Создана папка: {out_dir}", False)
                except Exception as e:
                    self.finished.emit(False, f"Не удалось создать папку {out_dir}: {e}")
                    return

            if all_360:
                # Режим 360° – объединение через MP4Box
                if self.encoding_enabled:
                    self.log.emit("Перекодировка 360° видео приведёт к потере сферических метаданных. "
                                  "Обработка будет выполнена без перекодировки.", True)
                    self.encoding_enabled = False

                # Проверка ускорения
                if self.speed != 1.0:
                    self.log.emit("Ускорение 360° видео в данный момент не поддерживается. "
                                  "Объединение будет выполнено без ускорения.", True)
                    self.speed = 1.0   # принудительно отключаем

                mp4box = VideoTools.get_mp4box_path()
                if not mp4box:
                    self.finished.emit(False, "MP4Box не найден. Установите GPAC для объединения 360° видео. https://gpac.io/downloads/gpac-nightly-builds")
                    return

                self.status.emit("Объединение 360° видео через MP4Box...")
                encode_start = time.time()

                total_size = sum(os.path.getsize(f) for f in raw_files)

                tmp_merged = self.output_file + ".tmp.mp4"
                cmd = [mp4box, '-add', raw_files[0]]
                for f in raw_files[1:]:
                    cmd += ['-cat', f]
                cmd += ['-new', tmp_merged]

                # Запускаем MP4Box без перенаправления stdout/stderr, чтобы избежать блокировки буферов
                self._process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
                )

                # Цикл ожидания с обновлением прогресса по размеру файла
                last_percent = 0.0
                while self._process.poll() is None:
                    if self._is_canceled:
                        self._process.terminate()
                        try:
                            self._process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            self._process.kill()
                            self._process.wait()
                        break
                    if os.path.exists(tmp_merged):
                        current_size = os.path.getsize(tmp_merged)
                        percent = min(current_size / total_size * 100.0, 99.9) if total_size > 0 else 0.0
                    else:
                        percent = 0.0
                    if abs(percent - last_percent) >= 0.5:
                        self.progress.emit(percent)
                        last_percent = percent
                    time.sleep(0.2)

                # Обработка отмены
                if self._is_canceled:
                    if os.path.exists(tmp_merged):
                        os.unlink(tmp_merged)
                    self.finished.emit(False, "Отменено.")
                    return

                # Проверка ошибок MP4Box
                if self._process.returncode != 0:
                    self.finished.emit(False, f"Ошибка MP4Box (код {self._process.returncode}). "
                                              "Возможно, файлы повреждены или недоступны.")
                    if os.path.exists(tmp_merged):
                        os.unlink(tmp_merged)
                    return

                # Успех – заменяем выходной файл
                os.replace(tmp_merged, self.output_file)

                total_str = self.format_duration(time.time() - self._start_time)
                encode_str = self.format_duration(time.time() - encode_start)

                self.progress.emit(100.0)
                self.finished.emit(True, f"Обработка 360° видео завершена за {total_str} (объединение {encode_str}).")
                return

            # 3. Параллельная проверка, восстановление и подсчёт длительности
            self.status.emit("Проверка и восстановление файлов...")
            files = []
            total_src_duration = 0.0
            repaired_count = 0
            lock = threading.Lock()
            total_to_check = len(raw_files)
            completed = 0

            # Сохраняем исходный порядок для быстрой сортировки в конце
            original_order = {path: idx for idx, path in enumerate(raw_files)}

            # Создаём временную директорию в системной TEMP-папке
            temp_dir = tempfile.mkdtemp(prefix="svj_repaired_")
            self._temp_files_to_clean.append(temp_dir)   # будет удалена рекурсивно в finally

            def process_file(f):
                nonlocal repaired_count, total_src_duration, completed
                if self._is_canceled:
                    return None

                dur, valid = VideoTools.get_video_info(f)

                if self._is_canceled:
                    return None

                if valid:
                    with lock:
                        total_src_duration += dur
                        files.append(f)
                        completed += 1
                        self.progress_verify.emit(completed, total_to_check)
                    return f
                else:
                    self.log.emit(f"Битый файл обнаружен: {os.path.basename(f)}", True)
                    # Восстановленный файл создаём во временной папке
                    tmp_repaired = os.path.join(temp_dir, os.path.basename(f) + ".repaired.mp4")

                    repair_success = VideoTools.repair_video(f, tmp_repaired)
                    if repair_success:
                        dur2, valid2 = VideoTools.get_video_info(tmp_repaired)
                    else:
                        valid2 = False

                    if valid2:
                        # Заменяем оригинальный путь восстановленным файлом (он останется во временной папке)
                        with lock:
                            total_src_duration += dur2
                            files.append(tmp_repaired)   # <-- используем временный файл
                            repaired_count += 1
                            completed += 1
                            self.progress_verify.emit(completed, total_to_check)
                        self.log.emit(f"Файл восстановлен: {os.path.basename(f)}", False)
                        return tmp_repaired
                    else:
                        self.log.emit(f"Не удалось восстановить: {os.path.basename(f)}", True)
                        if os.path.exists(tmp_repaired):
                            os.remove(tmp_repaired)
                        with lock:
                            completed += 1
                            self.progress_verify.emit(completed, total_to_check)
                        return None

            executor = ThreadPoolExecutor(max_workers=4)
            try:
                futures = {executor.submit(process_file, f): i for i, f in enumerate(raw_files)}
                for future in as_completed(futures):
                    if self._is_canceled:
                        break
                    try:
                        future.result()
                    except Exception:
                        pass
            finally:
                if not self._is_canceled:
                    executor.shutdown(wait=True)

            # После завершения проверки восстанавливаем обычный формат прогресс-бара
            self.progress_verify.emit(0, 0)   # сообщим GUI, что проверка закончилась

            if repaired_count > 0:
                self.log.emit(f"Восстановлено файлов: {repaired_count}", False)

            if not files:
                self.finished.emit(False, "Не найдено ни одного читаемого видеофайла.")
                return

            # Быстрое восстановление порядка файлов
            files.sort(key=lambda p: original_order.get(p, len(raw_files)))

            if self.encoding_enabled or self.speed != 1.0:
                effective_duration = total_src_duration / self.speed if self.speed > 0 else total_src_duration
            else:
                effective_duration = total_src_duration

            if self.encoding_enabled:
                self.log.emit(
                    f"Общая длительность исходных: {self.format_duration(total_src_duration)}, "
                    f"после ускорения: {self.format_duration(effective_duration)}", False)
            else:
                if self.speed != 1.0:
                    self.log.emit(
                        f"Общая длительность исходных: {self.format_duration(total_src_duration)}, "
                        f"после ускорения: {self.format_duration(effective_duration)}", False)
                else:
                    self.log.emit(
                        f"Общая длительность исходных: {self.format_duration(total_src_duration)}", False)

            if self._is_canceled:
                self.finished.emit(False, "Отменено!")
                return
            self.status.emit("Подготовка временного списка...")
            with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False, encoding='utf-8') as list_file:
                list_path = list_file.name
                for f in files:
                    safe_path = f.replace("'", r"'\''")
                    list_file.write(f"file '{safe_path}'\n")

            try:
                self.status.emit("Запуск кодирования...")
                args = VideoTools.get_args_for_ffmpeg(
                    list_path, self.output_file, self.speed, self.target_fps,
                    self.vcodec, self.quality, self.preset, self.include_audio, self.encoding_enabled
                )
                if not args or os.path.basename(args[0]) != 'ffmpeg':
                    args.insert(0, 'ffmpeg')

                encode_start = time.time()
                self._process = subprocess.Popen(
                    args,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    universal_newlines=True, encoding='utf-8', errors='replace',
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
                )

                time_pattern = re.compile(r'time=(\d+):(\d+):(\d+)\.(\d+)')
                last_percent = -1.0
                speed_samples = []           # (real_time, video_time)
                last_real_time = None
                last_video_time = None
                prev_video_time = -1.0       # для монотонности

                for line in self._process.stderr:
                    if self._is_canceled:
                        break
                    match = time_pattern.search(line)
                    if match and effective_duration > 0:
                        h, m, s, frac = match.groups()
                        raw_video_time = int(h)*3600 + int(m)*60 + int(s) + int(frac)/100.0
                        # Пропускаем, если время уменьшилось (немонотонность)
                        if raw_video_time < prev_video_time:
                            continue
                        prev_video_time = raw_video_time
                        current_video_time = raw_video_time
                        percent = min(current_video_time / effective_duration * 100, 100.0)

                        now_real = time.time()
                        if last_real_time is not None and last_video_time is not None:
                            dt_real = now_real - last_real_time
                            dt_video = current_video_time - last_video_time
                            if dt_real > 0 and dt_video > 0:
                                speed_samples.append((now_real, current_video_time))
                                # Окно анализа — 60 секунд
                                while speed_samples and (now_real - speed_samples[0][0]) > 120:
                                    speed_samples.pop(0)
                        last_real_time = now_real
                        last_video_time = current_video_time

                        # Обновляем прогресс и ETA только при изменении процента
                        if abs(percent - last_percent) >= 0.1 and percent >= last_percent:
                            last_percent = percent
                            self.progress.emit(percent)

                            # Расчёт ETA по средней скорости за окно
                            if len(speed_samples) >= 2:
                                first_real = speed_samples[0][0]
                                first_video = speed_samples[0][1]
                                last_real = speed_samples[-1][0]
                                last_video = speed_samples[-1][1]
                                window_real = last_real - first_real
                                window_video = last_video - first_video
                                if window_real > 0 and window_video > 0:
                                    avg_speed = window_video / window_real
                                    remaining_video = effective_duration - current_video_time
                                    remaining_real = remaining_video / avg_speed if avg_speed > 0 else 0.0
                                    if remaining_real < 0:
                                        remaining_real = 0.0
                                    elapsed = now_real - encode_start
                                    self._last_eta_str = (
                                        f"Осталось: {self.format_duration(remaining_real)} "
                                        f"(прошло {self.format_duration(elapsed)})"
                                    )
                                    self.eta_update.emit(self._last_eta_str)
                                else:
                                    self.eta_update.emit("Осталось: …")
                            else:
                                if hasattr(self, '_last_eta_str') and self._last_eta_str:
                                    self.eta_update.emit(self._last_eta_str)
                                else:
                                    elapsed = now_real - encode_start
                                    self.eta_update.emit(f"Осталось: ....  (прошло {self.format_duration(elapsed)})")

                    if 'Error' in line or 'Invalid' in line:
                        self._error_lines.append(line.strip())
                        self.log.emit(line.strip(), True)

                try:
                    if self._is_canceled:
                        self._process.wait(timeout=10)
                    else:
                        self._process.wait()
                except subprocess.TimeoutExpired:
                    self._process.terminate()
                    try:
                        self._process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self._process.kill()
                        self._process.wait()

                encode_time = time.time() - encode_start
                elapsed_total = time.time() - self._start_time
                encode_str = self.format_duration(encode_time)
                total_str = self.format_duration(elapsed_total)
                self.eta_update.emit("")

                if self._is_canceled:
                    self.finished.emit(False, f"Отменено после {total_str} (кодирование {encode_str}).")
                elif self._process.returncode == 0:
                    self.progress.emit(100)
                    if self.sort_mode == 1 and files:
                        # Ищем файл с максимальным числовым номером,
                        # но сохраняем его исходное строковое представление
                        # (с ведущими нулями: "06" → "06", "000404" → "000404").
                        best_num = -1
                        best_name = ""
                        for f in files:
                            name = os.path.splitext(os.path.basename(f))[0]
                            num = self.extract_last_number(name)
                            if num != -1 and num > best_num:
                                best_num = num
                                best_name = name
                        if best_num != -1:
                            new_num_str = self.extract_last_number_str(best_name)
                            self.update_last_number.emit(new_num_str)
                            self.update_last_number_file.emit(new_num_str)
                    self.finished.emit(True, f"Обработка завершена за {total_str} (кодирование {encode_str}).")
                else:
                    err_detail = "\n".join(self._error_lines[-3:]) if self._error_lines else "см. лог"
                    self.finished.emit(False, f"Ошибка FFmpeg (код {self._process.returncode})\n{err_detail}")

            except FileNotFoundError as fnf_error:
                self.finished.emit(False, f"FFmpeg не найден: {fnf_error}")
            finally:
                if os.path.exists(list_path):
                    os.unlink(list_path)
                # Удаляем временную папку с восстановленными файлами
                self._cleanup_temp_files() # очистка временных файлов

        except Exception as e:
            self.finished.emit(False, f"Ошибка: {str(e)}")
            # Даже при исключении пытаемся подчистить временные файлы
            self._cleanup_temp_files() # очистка временных файлов

    def _cleanup_temp_files(self): # очистка временных файлов
        for item in self._temp_files_to_clean:
            try:
                if os.path.isdir(item):
                    shutil.rmtree(item, ignore_errors=True)
                elif os.path.isfile(item):
                    os.remove(item)
            except Exception:
                pass
        self._temp_files_to_clean.clear()

# ----------------- Главное окно -----------------
class MainWindow(QMainWindow):
    app_title = title
    app_ver = ver

    def __init__(self):
        super().__init__()

        self.setWindowTitle(f"{self.app_title} {self.app_ver}")
        self.settings = QSettings(self.app_title, "Config")

        # --- Миграция настроек со старого имени "VideoSpeedUp" ---
        # Выполняется один раз: если в новой ветке реестра/ini ещё ничего нет,
        # копируем все ключи из старой.
        if not self.settings.allKeys():
            old_settings = QSettings("VideoSpeedUp", "Config")
            old_keys = old_settings.allKeys()
            if old_keys:
                for key in old_keys:
                    self.settings.setValue(key, old_settings.value(key))
                self.settings.sync() # сохранить в реестр

                old_settings.clear() # очистить старое хранилище
                old_settings.sync() # сохранить в реестр

        self._processing = False

        self._last_progress = 0
        self._show_eta = False
        self._ignore_worker_signals = False

        # Флаги ручного выбора даты в календаре (для unicode-режима)
        self._start_date_user_changed = False
        self._end_date_user_changed = False
        self._last_number_before_unicode = ""
        self._end_number_before_unicode = ""

        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        font = QFont()
        font.setPointSize(10)
        QApplication.instance().setFont(font)

        self.log_text = RuTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        log_font = QFont("Courier New")
        log_font.setPointSize(9)
        self.log_text.setFont(log_font)
        # Разрешаем очистку лога клавишей Delete
        self.log_text.installEventFilter(self)

        self.restore_settings()

        # Проверка кодеков
        self.available_codecs = []
        self.available_codec_ids = []
        for codec_id, display in [
            ("hevc_nvenc", "HEVC (H.265)"),
            ("h264_nvenc", "H.264"),
            ("av1_nvenc", "AV1")
        ]:
            if VideoTools.check_encoder_support(codec_id):
                self.available_codecs.append(display)
                self.available_codec_ids.append(codec_id)

        if not self.available_codecs:
            self._show_auto_close_message("Ошибка", "Нет аппаратных энкодеров NVENC.",
                                         QMessageBox.Icon.Critical, is_error=True)
            sys.exit(1)

        if self.saved_codec_id not in self.available_codec_ids:
            self.saved_codec_id = self.available_codec_ids[0]

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setSpacing(4)

        # --- Группа параметров ---
        settings_group = QGroupBox("Параметры")
        settings_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        form_layout = QVBoxLayout(settings_group)

        # Исходные файлы и папки
        form_layout.addWidget(QLabel("Исходные файлы и папки:"))
        self.folder_list = FolderListWidget()
        self.folder_list.setMaximumHeight(150)
        form_layout.addWidget(self.folder_list)

        self._empty_hint_label = QLabel("Перетащите файлы и папки в область выше")
        self._empty_hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_hint_label.setStyleSheet("color: gray;")
        form_layout.addWidget(self._empty_hint_label)
        self._empty_hint_label.setVisible(self.folder_list.count() == 0)
        self.folder_list.model().rowsInserted.connect(lambda: self._empty_hint_label.setVisible(False))
        self.folder_list.model().rowsRemoved.connect(lambda: self._empty_hint_label.setVisible(self.folder_list.count() == 0))

        btn_layout = QHBoxLayout()
        add_folder_btn = QPushButton("Добавить папку")
        add_folder_btn.clicked.connect(self.add_folders)
        btn_layout.addWidget(add_folder_btn)
        add_file_btn = QPushButton("Добавить файлы")
        add_file_btn.clicked.connect(self.add_files)
        btn_layout.addWidget(add_file_btn)
        clear_btn = QPushButton("Очистить список")
        clear_btn.clicked.connect(self.clear_sources)
        btn_layout.addWidget(clear_btn)
        form_layout.addLayout(btn_layout)

        # Выходной файл
        out_layout = QHBoxLayout()
        out_layout.addWidget(QLabel("Выходной файл:"))
        self.out_edit = DropLineEdit()
        self.out_edit.setPlaceholderText("Куда сохранить результат...")
        if self.saved_output:
            self.out_edit.setText(self.saved_output)
        out_layout.addWidget(self.out_edit)
        self.out_btn = QPushButton("Обзор...")
        self.out_btn.clicked.connect(self.select_output)
        out_layout.addWidget(self.out_btn)
        form_layout.addLayout(out_layout)

        # --- Блок сортировки ---
        sort_group = QGroupBox("Сортировка")
        sort_layout = QVBoxLayout(sort_group)

        self.sort_btn_group = QButtonGroup()
        self.sort_asc_radio = QRadioButton("По возрастанию")
        self.sort_num_radio = QRadioButton("Порядковый номер (")
        self.sort_btn_group.addButton(self.sort_asc_radio, 0)
        self.sort_btn_group.addButton(self.sort_num_radio, 1)

        sort_layout.addWidget(self.sort_asc_radio)

        num_line_layout = QHBoxLayout()
        num_line_layout.addWidget(self.sort_num_radio)

        # Отрицательный отступ: сдвигает чекбокс вплотную к тексту радиокнопки
        num_line_layout.addSpacing(-10)

        # Галочка «в Unicode» — при включении line edits заменяются календарями
        self.unicode_check = QCheckBox("в Unix timestamp) c")

        # Уменьшаем зазор между индикатором чекбокса и его текстом (по умолчанию ~6 px)
        self.unicode_check.setStyleSheet("QCheckBox { spacing: 2px; }")

        self.unicode_check.setToolTip(
            "Показывать календари вместо полей ввода номеров.\n"
            "Выбранная дата записывается как Unix timestamp (секунды с 1970)."
        )
        self.unicode_check.toggled.connect(self.toggle_unicode_mode)
        num_line_layout.addWidget(self.unicode_check)

        # --- Стартовое значение: поле ввода ИЛИ календарь ---
        self.last_number_edit = RuLineEdit()
        self.last_number_edit.setPlaceholderText("Введите №")
        self.last_number_edit.setFixedWidth(85)
        self.last_number_edit.setToolTip("Последний обработанный номер")
        if self.saved_last_number:
            self.last_number_edit.setText(self.saved_last_number)
        num_line_layout.addWidget(self.last_number_edit)

        self.date_picker_start = RuDateTimeEdit()
        self.date_picker_start.setCalendarPopup(True)
        self.date_picker_start.setDisplayFormat("dd.MM.yyyy HH:mm:ss")
        self.date_picker_start.setDateTime(QDateTime.currentDateTime())
        self.date_picker_start.setToolTip("Последний обработанный номер в Unix timestamp")
        self.date_picker_start.setFixedWidth(140)
        self.date_picker_start.dateTimeChanged.connect(self.on_start_date_selected)
        num_line_layout.addWidget(self.date_picker_start)

        self.label_po = QLabel("по")
        num_line_layout.addWidget(self.label_po)

        # --- Конечное значение: поле ввода ИЛИ календарь ---
        self.end_number_edit = RuLineEdit()
        self.end_number_edit.setPlaceholderText("Введите №")
        self.end_number_edit.setFixedWidth(85)
        self.end_number_edit.setToolTip("Конечный обрабатываемый номер")
        if self.saved_end_number:
            self.end_number_edit.setText(self.saved_end_number)
        num_line_layout.addWidget(self.end_number_edit)

        self.date_picker_end = RuDateTimeEdit()
        self.date_picker_end.setCalendarPopup(True)
        self.date_picker_end.setDisplayFormat("dd.MM.yyyy HH:mm:ss")
        self.date_picker_end.setDateTime(QDateTime.currentDateTime())
        self.date_picker_end.setToolTip("Конечный обрабатываемый номер в Unix timestamp")
        self.date_picker_end.setFixedWidth(140)
        self.date_picker_end.dateTimeChanged.connect(self.on_end_date_selected)
        num_line_layout.addWidget(self.date_picker_end)

        self.dup_to_folder_check = QCheckBox("Дублировать в папку")
        self.dup_to_folder_check.setChecked(self.saved_dup_to_folder)
        self.dup_to_folder_check.setToolTip("Дублировать в исходную папку")
        num_line_layout.addWidget(self.dup_to_folder_check)

        num_line_layout.addStretch()
        sort_layout.addLayout(num_line_layout)

        if self.saved_sort_mode == 1:
            self.sort_num_radio.setChecked(True)
        else:
            self.sort_asc_radio.setChecked(True)

        self.toggle_last_number_field(self.saved_sort_mode)
        self.sort_btn_group.idToggled.connect(self.toggle_last_number_field)

        form_layout.addWidget(sort_group)

        for path in self.saved_sources:
            path = os.path.normpath(path)
            self.folder_list.addItem(path)
        self._empty_hint_label.setVisible(self.folder_list.count() == 0)

        self.try_read_last_number_from_folder()

        # Восстанавливаем сохранённую дату в календарях.
        # ВАЖНО: блокируем сигналы, иначе setDateTime вызовет on_start_date_selected,
        # который перезапишет last_number_edit таймстампом (даже в обычном режиме).
        self.date_picker_start.blockSignals(True)
        self.date_picker_end.blockSignals(True)
        if self.saved_last_datetime > 0:
            self.date_picker_start.setDateTime(QDateTime.fromSecsSinceEpoch(self.saved_last_datetime))
        if self.saved_end_datetime > 0:
            self.date_picker_end.setDateTime(QDateTime.fromSecsSinceEpoch(self.saved_end_datetime))
        self.date_picker_start.blockSignals(False)
        self.date_picker_end.blockSignals(False)

        # Восстанавливаем галочку «в Unicode».
        # Перед toggle запоминаем текущее содержимое полей — иначе при enabled=False
        # toggle затрёт восстановленное last_number пустой строкой
        # (изначально _last_number_before_unicode = "").
        self._last_number_before_unicode = self.last_number_edit.text().strip()
        self._end_number_before_unicode = self.end_number_edit.text().strip()
        self._start_date_user_changed = False
        self._end_date_user_changed = False

        self.unicode_check.blockSignals(True)
        self.unicode_check.setChecked(self.saved_unicode_mode)
        self.unicode_check.blockSignals(False)
        self.toggle_unicode_mode(self.saved_unicode_mode)

        # --- Строка: Ускорение, Целевой FPS, Звук ---
        common_layout = QHBoxLayout()
        common_layout.addWidget(QLabel("Ускорение (раз):"))
        self.speed_spin = SpinBox()
        self.speed_spin.setRange(0.1, 1000.0)
        self.speed_spin.setDecimals(2)
        self.speed_spin.setValue(self.saved_speed)
        self.speed_spin.setSingleStep(1.0)
        common_layout.addWidget(self.speed_spin)

        common_layout.addWidget(QLabel("Целевой FPS:"))
        self.fps_spin = SpinBox()
        self.fps_spin.setRange(1.0, 240.0)
        self.fps_spin.setDecimals(2)
        self.fps_spin.setValue(self.saved_fps)
        self.fps_spin.setSingleStep(1.0)
        common_layout.addWidget(self.fps_spin)

        self.audio_check = QCheckBox("Звук в видео")
        self.audio_check.setChecked(self.saved_include_audio)
        common_layout.addWidget(self.audio_check)
        common_layout.addStretch()
        form_layout.addLayout(common_layout)

        # --- Блок «Кодировка» ---
        self.encoding_group = QGroupBox("Кодировка")
        self.encoding_group.setCheckable(True)
        self.encoding_group.setChecked(self.saved_encoding_enabled)
        self.encoding_group.toggled.connect(self.on_encoding_toggled)
        encoding_layout = QVBoxLayout(self.encoding_group)

        codec_layout = QHBoxLayout()
        codec_layout.addWidget(QLabel("Кодек:"))
        self.codec_combo = QComboBox()
        self.codec_combo.addItems(self.available_codecs)
        saved_idx = self.available_codec_ids.index(self.saved_codec_id)
        self.codec_combo.setCurrentIndex(saved_idx)
        self.codec_combo.setMinimumWidth(105)
        codec_layout.addWidget(self.codec_combo)

        codec_layout.addWidget(QLabel("Качество:"))
        self.quality_spin = RuQSpinBox()
        self.quality_spin.setRange(1, 51)
        self.quality_spin.setValue(self.saved_quality)
        self.quality_spin.setFixedWidth(40)
        codec_layout.addWidget(self.quality_spin)

        codec_layout.addWidget(QLabel("Пресет:"))
        self.preset_combo = QComboBox()
        self.preset_combo.addItems(["p1", "p2", "p3", "p4", "p5", "p6", "p7"])
        self.preset_combo.setCurrentText(self.saved_preset)
        self.preset_combo.setFixedWidth(45)
        codec_layout.addWidget(self.preset_combo)
        codec_layout.addStretch()
        encoding_layout.addLayout(codec_layout)

        self.on_encoding_toggled(self.saved_encoding_enabled)
        form_layout.addWidget(self.encoding_group)

        self.fps_spin.setEnabled(self.encoding_group.isChecked())
        self.encoding_group.toggled.connect(lambda enabled: self.fps_spin.setEnabled(enabled))

        main_layout.addWidget(settings_group)

        # Прогресс и ETA
        self.progress_bar = QProgressBar()
        self.progress_bar.setFormat("")
        self.progress_bar.setValue(0)
        self.progress_bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        main_layout.addWidget(self.progress_bar)

        self.action_btn = QPushButton("Запустить")
        self.action_btn.clicked.connect(self.toggle_action)
        main_layout.addWidget(self.action_btn)

        main_layout.addWidget(self.log_text)

        self._worker = None
        self._thread = None

    def eventFilter(self, source, event):
        # Очистка только выделенного текста в логе по Delete
        if source is self.log_text and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Delete:
                cursor = self.log_text.textCursor()
                if cursor.hasSelection():
                    cursor.removeSelectedText()
                    self.log_text.setTextCursor(cursor)
                return True
        return super().eventFilter(source, event)

    @staticmethod
    def sanitize_filename(filename):
        forbidden = r'/:*?"<>|'
        for ch in forbidden:
            filename = filename.replace(ch, '')
        return filename

    def toggle_last_number_field(self, mode_id):
        enabled = (mode_id == 1)
        self.last_number_edit.setEnabled(enabled)
        self.end_number_edit.setEnabled(enabled)
        self.label_po.setEnabled(enabled)
        self.dup_to_folder_check.setEnabled(enabled)
        self.unicode_check.setEnabled(enabled)
        self.date_picker_start.setEnabled(enabled)
        self.date_picker_end.setEnabled(enabled)

    def on_start_date_selected(self, dt):
        """Записывает выбранную начальную дату в last_number_edit как Unix timestamp."""
        timestamp = dt.toSecsSinceEpoch()
        self.last_number_edit.setText(str(timestamp))
        self._start_date_user_changed = True
        self.append_log(
            f"Начальная дата: {dt.toString('dd.MM.yyyy HH:mm:ss')} → {timestamp}",
            False
        )

    def on_end_date_selected(self, dt):
        """Записывает выбранную конечную дату в end_number_edit как Unix timestamp."""
        timestamp = dt.toSecsSinceEpoch()
        self.end_number_edit.setText(str(timestamp))
        self._end_date_user_changed = True
        self.append_log(
            f"Конечная дата: {dt.toString('dd.MM.yyyy HH:mm:ss')} → {timestamp}",
            False
        )

    def _sync_ts_field_to_picker(self, field, picker, default_dt):
        """Программно синхронизирует календарь с полем, НЕ трогая поле.

        Если поле содержит положительный timestamp — устанавливает его в календарь.
        Если поле пустое или "0" — ставит default_dt в календарь,
        но поле оставляет как есть ("0"/"") — оно должно сохраниться при выходе.
        """
        text = field.text().strip()
        try:
            ts = int(text)
        except (ValueError, TypeError):
            ts = 0

        picker.blockSignals(True)
        if ts > 0:
            picker.setDateTime(QDateTime.fromSecsSinceEpoch(ts))
        else:
            picker.setDateTime(default_dt)
        picker.blockSignals(False)

    def toggle_unicode_mode(self, enabled):
        """Переключает видимость: поля ввода ↔ календари."""

        self.last_number_edit.setVisible(False)
        self.end_number_edit.setVisible(False)
        self.date_picker_start.setVisible(False)
        self.date_picker_end.setVisible(False)

        if enabled:
            # Запоминаем исходное содержимое полей — при выходе восстановим,
            # если пользователь не менял календарь
            self._last_number_before_unicode = self.last_number_edit.text().strip()
            self._end_number_before_unicode = self.end_number_edit.text().strip()
            self._start_date_user_changed = False
            self._end_date_user_changed = False

            self.date_picker_start.setVisible(True)
            self.date_picker_end.setVisible(True)

            # "0"/"" → календарь покажет дефолт, но поле останется "0"/""
            today_start = QDateTime(QDate.currentDate(), QTime(0, 0, 0))
            self._sync_ts_field_to_picker(
                self.last_number_edit, self.date_picker_start, today_start
            )
            now_dt = QDateTime.currentDateTime()
            self._sync_ts_field_to_picker(
                self.end_number_edit, self.date_picker_end, now_dt
            )
        else:
            self.last_number_edit.setVisible(True)
            self.end_number_edit.setVisible(True)

            # Если пользователь выбрал дату — пишем timestamp.
            # Если не выбирал — восстанавливаем исходное содержимое поля ("0"/""/старый ts).
            if self._start_date_user_changed:
                self.last_number_edit.setText(
                    str(self.date_picker_start.dateTime().toSecsSinceEpoch())
                )
            else:
                self.last_number_edit.setText(self._last_number_before_unicode)

            if self._end_date_user_changed:
                self.end_number_edit.setText(
                    str(self.date_picker_end.dateTime().toSecsSinceEpoch())
                )
            else:
                self.end_number_edit.setText(self._end_number_before_unicode)

    def try_read_last_number_from_folder(self):
        if not self.dup_to_folder_check.isChecked() or not self.sort_num_radio.isChecked():
            return
        if self.folder_list.count() == 0:
            return
        first_path = self.folder_list.item(0).text()
        if os.path.isdir(first_path):
            last_number_file = os.path.join(first_path, "LastNumber.txt")
            if os.path.exists(last_number_file):
                try:
                    with open(last_number_file, 'r') as f:
                        num = f.read().strip()
                        if num and num != self.last_number_edit.text():
                            self.last_number_edit.setText(num)
                            self.append_log(f"Прочитан последний номер из {last_number_file}: {num}", False)
                except Exception as e:
                    self.append_log(f"Ошибка чтения LastNumber.txt: {str(e)}", True)

    def save_last_number_to_folder(self, number_str):
        if not self.dup_to_folder_check.isChecked() or not self.sort_num_radio.isChecked():
            return
        if self.folder_list.count() == 0:
            return
        first_path = self.folder_list.item(0).text()
        if os.path.isdir(first_path):
            last_number_file = os.path.join(first_path, "LastNumber.txt")
            try:
                with open(last_number_file, 'w') as f:
                    f.write(number_str)
                self.append_log(f"Номер {number_str} записан в {last_number_file}", False)
            except Exception as e:
                self.append_log(f"Ошибка записи LastNumber.txt: {str(e)}", True)

    def clear_sources(self):
        self.folder_list.clear()

    def on_encoding_toggled(self, enabled):
        for child in self.encoding_group.findChildren(QWidget):
            if child != self.encoding_group:
                child.setEnabled(enabled)
        self.fps_spin.setEnabled(enabled)

    def add_folders(self):
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку с видео")
        if folder:
            folder = os.path.normpath(folder)
            if os.path.isdir(folder) and not self.folder_list._path_exists(folder):
                self.folder_list.addItem(folder)
                if self.folder_list.count() == 1:
                    self.try_read_last_number_from_folder()

    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Выберите видеофайлы", "",
            "Видео (*.mp4 *.ts *.mov *.avi *.mkv *.lrf *.osv);;Все файлы (*.*)")
        for f in files:
            f = os.path.normpath(f)
            if os.path.isfile(f) and not self.folder_list._path_exists(f):
                self.folder_list.addItem(f)

    def select_output(self):
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить как", "", "MP4 файлы (*.mp4);;Все файлы (*)")
        if file_path:
            file_path = os.path.normpath(file_path)
            directory, filename = os.path.split(file_path)
            safe_filename = self.sanitize_filename(filename)
            safe_path = os.path.join(directory, safe_filename)
            self.out_edit.setText(safe_path)

    def toggle_action(self):
        if self.action_btn.text() == "Запустить":
            self.start_processing()
        else:
            self.cancel_processing()

    def start_processing(self):

        self._ignore_worker_signals = False    # разрешаем сигналы для нового воркера

        if self._processing:
            return
        sources = [self.folder_list.item(i).text() for i in range(self.folder_list.count())]

        if not sources:
            self._show_auto_close_message("Ошибка", "Добавьте хотя бы один исходный файл или папку.",
                                         QMessageBox.Icon.Warning, is_error=True)
            return
        output_file = self.out_edit.text().strip().strip('"\'')
        if not output_file:
            self._show_auto_close_message("Ошибка", "Укажите путь для выходного файла.",
                                         QMessageBox.Icon.Warning, is_error=True)
            return

        # Проверка существования выходного файла
        if os.path.exists(output_file):
            msg = QMessageBox(self)
            msg.setWindowTitle(f"{self.app_title} {self.app_ver}")
            msg.setText(f"Файл \"{output_file}\" уже существует.\nПерезаписать его?")
            msg.setIcon(QMessageBox.Icon.Question)
            yes_btn = msg.addButton(QMessageBox.StandardButton.Yes)
            no_btn = msg.addButton(QMessageBox.StandardButton.No)
            yes_btn.setText("Да")
            no_btn.setText("Нет")
            msg.exec()
            if msg.clickedButton() != yes_btn:
                return

        encoding_enabled = self.encoding_group.isChecked()
        speed = self.speed_spin.value()
        if speed <= 0:
            self._show_auto_close_message("Ошибка", "Скорость должна быть больше 0.",
                                         QMessageBox.Icon.Warning, is_error=True)
            return
        target_fps = self.fps_spin.value() if encoding_enabled else 0.0

        sort_mode = self.sort_btn_group.checkedId()
        last_number = self.last_number_edit.text().strip() if sort_mode == 1 else ""
        end_number = self.end_number_edit.text().strip() if sort_mode == 1 else ""

        if sort_mode == 1 and last_number and end_number:
            try:
                ln = int(last_number)
                en = int(end_number)
                if en <= ln:
                    self._show_auto_close_message("Ошибка",
                        "Конечный номер должен быть больше последнего обработанного.",
                        QMessageBox.Icon.Warning, is_error=True)
                    return
            except ValueError:
                pass

        if len(sources) == 1:
            source_log = sources[0]
        else:
            source_log = f"{sources[0]}… и ещё {len(sources)-1}"

        self.append_log("-----------------------------------------------------", False, show_time=False)
        self.append_log(f"Источники: {source_log}", False, show_time=False)
        self.append_log(f"Выходной файл: {output_file}", False, show_time=False)
        self.append_log(f"Ускорение: {speed:.2f}x", False, show_time=False)

        if encoding_enabled:
            self.append_log(f"Целевой FPS: {target_fps:.2f}", False, show_time=False)
            self.append_log(f"Кодек: {self.codec_combo.currentText()}, Качество: {self.quality_spin.value()}, "
                            f"Пресет: {self.preset_combo.currentText()}", False, show_time=False)
        else:
            self.append_log("Режим без перекодирования видео", False, show_time=False)

        self.append_log(f"Звук: {'включён' if self.audio_check.isChecked() else 'выключен'}", False, show_time=False)
        self.append_log(f"Сортировка: {'порядковый номер' if sort_mode == 1 else 'по возрастанию'}", False, show_time=False)
        if sort_mode == 1:
            self.append_log(f"Последний обработанный номер: {last_number}", False, show_time=False)
            if end_number:
                self.append_log(f"Конечный обрабатываемый номер: {end_number}", False, show_time=False)
        self.append_log("-----------------------------------------------------", False, show_time=False)

        self._processing = True
        self.action_btn.setText("Отмена")
        self.action_btn.setEnabled(True)
        self.progress_bar.setFormat("")
        self.progress_bar.setValue(0)

        idx = self.codec_combo.currentIndex()
        vcodec = self.available_codec_ids[idx] if self.available_codec_ids else 'hevc_nvenc'
        quality = self.quality_spin.value()
        preset = self.preset_combo.currentText()
        include_audio = self.audio_check.isChecked()

        self._thread = QThread()
        self._worker = EncodeWorker(sources, output_file, speed, target_fps,
                                   vcodec, quality, preset, include_audio, encoding_enabled,
                                   sort_mode, last_number, end_number)
        self._worker.moveToThread(self._thread)

        self._thread.started.connect(self._worker.run)
        self._worker.progress_collect.connect(self.on_progress_collect)
        self._worker.progress_verify.connect(self.on_progress_verify)
        self._worker.progress.connect(self.on_progress_update)
        self._worker.eta_update.connect(self.on_eta_update)
        self._worker.status.connect(lambda msg: self.log_text.append(f"{self.time_stamp()} {msg}"))
        self._worker.log.connect(self.append_log)
        self._worker.finished.connect(self.on_finished)
        self._worker.finished.connect(self._thread.quit)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.update_last_number.connect(self.on_last_number_updated)
        self._worker.update_last_number_file.connect(self.save_last_number_to_folder)
        self._thread.finished.connect(self._thread.deleteLater)
        self._thread.start()

    def on_progress_collect(self, count):
        if self._ignore_worker_signals:
            return
        self.progress_bar.setFormat(f"Найдено файлов: {count}")
        self.progress_bar.setValue(0)   # можно заполнять полосу, но достаточно текста

    def on_progress_update(self, value: float):
        if self._ignore_worker_signals:
            return
        self._last_progress = f"{value:.1f}"
        if not self._show_eta:
            self.progress_bar.setFormat(f"{value:.1f}%")
        self.progress_bar.setValue(int(value))

    def on_eta_update(self, text):
        if self._ignore_worker_signals:
            return
        if text:
            self._show_eta = True
            self.progress_bar.setFormat(f"{self._last_progress}% {text}")
        else:
            self._show_eta = False
            self.progress_bar.setFormat("")

    def on_progress_verify(self, completed, total):
        if self._ignore_worker_signals:
            return
        self._show_eta = False
        if total > 0:
            percent = int(completed / total * 100)
            self.progress_bar.setValue(percent)
            self.progress_bar.setFormat(f"{completed}/{total}")

        else:
            self.progress_bar.setFormat("")
            self.progress_bar.setValue(0)

    def on_last_number_updated(self, new_number):
        """Обновляет поле и (в unicode-режиме) календарь новым последним номером."""
        self.last_number_edit.setText(new_number)

        # В unicode-режиме синхронизируем календарь, чтобы он отображал
        # дату последнего обработанного файла
        if self.unicode_check.isChecked():
            try:
                ts = int(str(new_number).strip())
            except (ValueError, TypeError):
                ts = 0
            if ts > 0:
                self.date_picker_start.blockSignals(True)
                self.date_picker_start.setDateTime(QDateTime.fromSecsSinceEpoch(ts))
                self.date_picker_start.blockSignals(False)
                # Значение актуально — при выходе из unicode запишем его же
                self._start_date_user_changed = True

    def cancel_processing(self):
        if self._worker:
            self._ignore_worker_signals = True   # блокируем сигналы от старого воркера

            self._worker.cancel()
            self.action_btn.setEnabled(False)

    def append_log(self, msg, is_error, show_time=True):
        self.log_text.setTextColor(QColor("red") if is_error else QColor("black"))
        if show_time:
            self.log_text.append(f"{self.time_stamp()} {msg}")
        else:
            self.log_text.append(msg)
        if is_error:
            self.log_text.setTextColor(QColor("black"))

    @staticmethod
    def time_stamp() -> str:
        """Возвращает текущее время в формате HHMMSS."""
        t = time.localtime()
        return f"{t.tm_hour:02d}{t.tm_min:02d}{t.tm_sec:02d}"

    def on_finished(self, success, msg):
        self._ignore_worker_signals = True   # блокируем сигналы от старого воркера

        self._processing = False
        self.action_btn.setText("Запустить")
        self.action_btn.setEnabled(True)
        self.progress_bar.setFormat("")
        self.progress_bar.setValue(0)

        if success:
            self._show_auto_close_message("Успех!", msg, QMessageBox.Icon.Information, is_error=False)
        else:
            self._show_auto_close_message("Предупреждение!", msg, QMessageBox.Icon.Warning, is_error=True)

    def _show_auto_close_message(self, title, text, icon, is_error=False):
        self.append_log(f"Сообщение: {text}", is_error)
        msg = QMessageBox(self)
        msg.setWindowTitle(f"{self.app_title} {self.app_ver}")
        msg.setText(text)
        msg.setIcon(icon)
        msg.setStandardButtons(QMessageBox.StandardButton.Ok)
        QTimer.singleShot(4000, msg.close)
        msg.exec()

    def restore_settings(self):
        self.saved_sources = self.settings.value("sources", [])
        self.saved_output = self.settings.value("output_file", "")
        self.saved_encoding_enabled = bool(int(self.settings.value("encoding_enabled", 1)))
        self.saved_speed = float(self.settings.value("speed", 30.0))
        self.saved_fps = float(self.settings.value("fps", 60.0))
        self.saved_codec_id = self.settings.value("codec_id", "hevc_nvenc")
        self.saved_quality = int(self.settings.value("quality", 35))
        self.saved_preset = self.settings.value("preset", "p4")
        self.saved_include_audio = bool(int(self.settings.value("include_audio", 1)))
        self.saved_sort_mode = int(self.settings.value("sort_mode", 0))
        self.saved_last_number = self.settings.value("last_number", "")
        self.saved_end_number = self.settings.value("end_number", "")
        self.saved_dup_to_folder = bool(int(self.settings.value("dup_to_folder", 0)))

        # настройки для календарей
        self.saved_last_datetime = int(self.settings.value("last_datetime", 0))
        self.saved_end_datetime = int(self.settings.value("end_datetime", 0))
        self.saved_unicode_mode = bool(int(self.settings.value("unicode_mode", 0)))

        geometry = self.settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
        else:
            self.resize(820, 820)

    def closeEvent(self, event):

        if self._worker and self._processing:
            self._worker.cancel()
            if self._worker._process and self._worker._process.poll() is None:
                try:
                    self._worker._process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self._worker._process.kill()
                    self._worker._process.wait()
            if self._thread and self._thread.isRunning():
                self._thread.quit()
                self._thread.wait(3000)

        self.settings.setValue("geometry", self.saveGeometry())
        sources = [self.folder_list.item(i).text() for i in range(self.folder_list.count())]
        self.settings.setValue("sources", sources)
        self.settings.setValue("output_file", self.out_edit.text().strip())
        self.settings.setValue("encoding_enabled", int(self.encoding_group.isChecked()))
        self.settings.setValue("speed", self.speed_spin.value())
        self.settings.setValue("fps", self.fps_spin.value())

        idx = self.codec_combo.currentIndex()
        if 0 <= idx < len(self.available_codec_ids):
            self.settings.setValue("codec_id", self.available_codec_ids[idx])

        self.settings.setValue("quality", self.quality_spin.value())
        self.settings.setValue("preset", self.preset_combo.currentText())
        self.settings.setValue("include_audio", int(self.audio_check.isChecked()))
        self.settings.setValue("sort_mode", self.sort_btn_group.checkedId())
        self.settings.setValue("last_number", self.last_number_edit.text().strip())
        self.settings.setValue("end_number", self.end_number_edit.text().strip())
        self.settings.setValue("dup_to_folder", int(self.dup_to_folder_check.isChecked()))

        # настройки для календарей
        self.settings.setValue("last_datetime", self.date_picker_start.dateTime().toSecsSinceEpoch())
        self.settings.setValue("end_datetime", self.date_picker_end.dateTime().toSecsSinceEpoch())
        self.settings.setValue("unicode_mode", int(self.unicode_check.isChecked()))

        super().closeEvent(event)

# ----------------- Кастомный список с D&D и Delete -----------------
class FolderListWidget(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                path = url.toLocalFile()
                path = os.path.normpath(path)
                if os.path.isdir(path) and not self._path_exists(path):
                    self.addItem(path)
                    if self.count() == 1:
                        main_win = self._get_main_window()
                        if main_win:
                            main_win.try_read_last_number_from_folder()
                elif os.path.isfile(path):
                    ext = os.path.splitext(path)[1].lower()
                    if ext in ('.mp4', '.ts', '.mov', '.avi', '.mkv', '.lrf', '.osv') and not self._path_exists(path):
                        self.addItem(path)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Delete:
            for item in self.selectedItems():
                self.takeItem(self.row(item))
        else:
            super().keyPressEvent(event)

    def _path_exists(self, path):
        for i in range(self.count()):
            if self.item(i).text() == path:
                return True
        return False

    def _get_main_window(self):
        p = self.parent()
        while p is not None:
            if isinstance(p, MainWindow):
                return p
            p = p.parent()
        return None

# ----------------- Переводит стандартное контекстное меню на русский -----------------
def translate_context_menu(menu):
    """Переводит стандартное контекстное меню на русский, сохраняя иконки и шорткаты."""
    replacements = {
        'Undo': 'Отменить',
        'Redo': 'Повторить',
        'Cut': 'Вырезать',
        'Copy': 'Копировать',
        'Paste': 'Вставить',
        'Delete': 'Удалить',
        'Select All': 'Выделить всё',
        'Step up': 'Шаг вверх',
        'Step down': 'Шаг вниз'
    }
    for action in menu.actions():
        if action.isSeparator():
            continue   # сепараторы не трогаем
        text = action.text().replace('&', '')
        for eng, rus in replacements.items():
            if eng in text:
                text = text.replace(eng, rus)
                break
        action.setText(text)

# ----------------- Кастомная строка для выходного файла с Drag&Drop -----------------
class DropLineEdit(QLineEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.textChanged.connect(self._remove_quotes)

    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu()
        translate_context_menu(menu)
        menu.exec(event.globalPos())

    def _remove_quotes(self, text):
        cleaned = text.replace('"', '').replace("'", '')
        if cleaned != text:
            cursor_pos = self.cursorPosition()
            self.blockSignals(True)
            self.setText(cleaned)
            self.blockSignals(False)
            self.setCursorPosition(min(cursor_pos, len(cleaned)))

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent):
        if event.mimeData().hasUrls():
            url = event.mimeData().urls()[0].toLocalFile()
            url = os.path.normpath(url)
            self.setText(url)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

# --------------------------- Порядковые номера -------------------------
class RuLineEdit(QLineEdit):
    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu()
        translate_context_menu(menu)
        menu.exec(event.globalPos())

# --------------------------- Ускорение и FPS ---------------------------
class SpinBox(QDoubleSpinBox): # Ускорение и FPS

    def contextMenuEvent(self, event):
        line_edit = self.lineEdit()
        menu = line_edit.createStandardContextMenu()
        translate_context_menu(menu)
        menu.exec(event.globalPos())

    def textFromValue(self, value):
        if value == int(value):
            return str(int(value))
        else:
            return f"{value:.2f}".rstrip('0').rstrip('.')

    def validate(self, text: str, pos: int):
        locale = self.locale()
        decimal_point = locale.decimalPoint()
        text = text.replace('.', decimal_point)
        return super().validate(text, pos)

    def valueFromText(self, text: str):
        text = text.replace('.', self.locale().decimalPoint())
        return super().valueFromText(text)

# --------------------------- Качество ---------------------------
class RuQSpinBox(QSpinBox):
    def contextMenuEvent(self, event):
        line_edit = self.lineEdit()
        menu = line_edit.createStandardContextMenu()
        translate_context_menu(menu)
        menu.exec(event.globalPos())

# --------------------------- Лог ---------------------------
class RuTextEdit(QTextEdit):
    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu()
        translate_context_menu(menu)
        menu.exec(event.globalPos())

# --------------------------- Календарь ---------------------------
class RuDateTimeEdit(QDateTimeEdit):
    def contextMenuEvent(self, event):
        line_edit = self.lineEdit()
        menu = line_edit.createStandardContextMenu()
        translate_context_menu(menu)
        menu.exec(event.globalPos())

#-------------------------------------------------------------------------------

if __name__ == '__main__':

    app = QApplication(sys.argv)

    icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")

    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        Application.message(
            "FFmpeg или FFprobe не найдены.\n\n"
            "Команда для Power Shell:\n"
            "\"winget install ffmpeg\"\n\n"
            "и перезапустите программу.",
            timeout=10,
        )
        sys.exit()

    window = MainWindow()
    window.show()

    update_thread = start_update_check(
        title, ver, window,
        log_callback=window.append_log,   # логирование в главное окно
        on_restart=Application.restart_program             # функция перезапуска
    )

    Application.cleanup_old_backup() # Удаляем старый .old файл, оставшийся от предыдущего обновления
    Application.cleanup_new_exe()    # Удаляем временный _new.exe, если остался после сбоя

    app.exec()