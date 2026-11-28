"""Voice root page: output, templates, member-name pre-generation and end-to-end test."""
from __future__ import annotations

import copy
from contextlib import ExitStack

from PySide6.QtCore import Qt, Signal, Slot, QSignalBlocker, QObject, QRunnable, QThreadPool
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
    QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QPushButton, QCheckBox, QGroupBox, QScrollArea)

from .voice_config import VOICES, ENGINES, WINDOWS_VOICES, QWEN_SPEAKERS, alert_fragments
from .voice_audio import output_devices


class _DeviceSignals(QObject):
    finished = Signal(object, object)


class _DeviceScan(QRunnable):
    def __init__(self):
        super().__init__()
        self.signals = _DeviceSignals()

    def run(self):
        try:
            devices, error = output_devices(), None
        except Exception as exc:
            devices, error = [], str(exc)
        self.signals.finished.emit(devices, error)


class VoicePanel(QWidget):
    requested = Signal(str, dict)

    def __init__(self, store):
        super().__init__()
        self.store = store
        self._busy = False
        self._device_scan = None
        self._synced_voice = None
        outer = QVBoxLayout(self)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); outer.addWidget(scroll)
        body = QWidget(); layout = QVBoxLayout(body); scroll.setWidget(body)
        title = QLabel('语音配置'); title.setObjectName('panelTitle'); layout.addWidget(title)
        note = QLabel('默认输出 CABLE Input；腾讯会议麦克风选择 CABLE Output 并解除静音。\n'
                      'Qwen 在独立 demo 服务中运行；Windows 在本机合成。Edge 为在线服务，文字会发送给微软。')
        note.setWordWrap(True); layout.addWidget(note)
        form = QFormLayout(); layout.addLayout(form); self.form = form
        self.engine = QComboBox()
        for label, value in ENGINES.items(): self.engine.addItem(label, value)
        self.engine.setObjectName('voice.engine'); form.addRow('语音引擎', self.engine)
        server_row = QHBoxLayout()
        self.server_url = QLineEdit(); self.server_url.setObjectName('voice.server_url')
        self.check_button = QPushButton('检查服务')
        server_row.addWidget(self.server_url, 1); server_row.addWidget(self.check_button)
        form.addRow('Qwen 服务地址', server_row)
        self.qwen_speaker = QComboBox(); self.qwen_speaker.addItems(QWEN_SPEAKERS)
        self.qwen_instruction = QLineEdit()
        form.addRow('Qwen 音色', self.qwen_speaker); form.addRow('Qwen 语气描述', self.qwen_instruction)
        self.qwen_mode = QComboBox()
        self.qwen_mode.addItem('随机模式（可调整语气变化）', True)
        self.qwen_mode.addItem('稳定模式（关闭两层随机采样）', False)
        self.qwen_mode.setObjectName('voice.qwen_do_sample')
        form.addRow('Qwen 生成模式', self.qwen_mode)
        self.qwen_temperature = QDoubleSpinBox(); self.qwen_temperature.setRange(.1, 2)
        self.qwen_temperature.setDecimals(2); self.qwen_temperature.setSingleStep(.05)
        self.qwen_temperature.setObjectName('voice.qwen_temperature')
        self.qwen_top_p = QDoubleSpinBox(); self.qwen_top_p.setRange(.01, 1)
        self.qwen_top_p.setDecimals(2); self.qwen_top_p.setSingleStep(.05)
        self.qwen_top_p.setObjectName('voice.qwen_top_p')
        form.addRow('Qwen temperature', self.qwen_temperature)
        form.addRow('Qwen top_p', self.qwen_top_p)
        self.sampling_hint = QLabel()
        self.sampling_hint.setWordWrap(True); form.addRow(self.sampling_hint)
        self.first_timeout = QSpinBox(); self.first_timeout.setRange(1, 15); self.first_timeout.setSuffix(' 秒')
        form.addRow('首段超时（自动兜底）', self.first_timeout)
        self.fallback = QCheckBox('服务失败或超时后使用 Windows 本地语音（默认开启）')
        form.addRow(self.fallback)
        self.windows_voice = QComboBox()
        for label, value in WINDOWS_VOICES.items(): self.windows_voice.addItem(label, value)
        self.windows_rate = QSpinBox(); self.windows_rate.setRange(-10, 10)
        form.addRow('Windows 音色 / 兜底', self.windows_voice); form.addRow('Windows 语速', self.windows_rate)
        device_row = QHBoxLayout()
        self.device = QComboBox(); self.device.setObjectName('voice.output_device'); self.device.setMinimumContentsLength(25)
        self.device.addItem('CABLE Input（自动匹配虚拟声卡）', 'CABLE Input')
        self.refresh_button = QPushButton('刷新设备')
        device_row.addWidget(self.device, 1); device_row.addWidget(self.refresh_button)
        form.addRow('播放设备', device_row)
        self.voice = QComboBox(); self.voice.addItems(VOICES); self.voice.setObjectName('voice.voice')
        form.addRow('Edge 音色预设', self.voice)
        self.pitch = QSpinBox(); self.pitch.setRange(-30, 100); self.pitch.setSuffix(' Hz'); self.pitch.setObjectName('voice.pitch')
        self.rate = QSpinBox(); self.rate.setRange(-50, 100); self.rate.setSuffix(' %'); self.rate.setObjectName('voice.rate')
        form.addRow('Edge 音调', self.pitch); form.addRow('Edge 语速', self.rate)
        self.single = QLineEdit(); self.single.setObjectName('voice.single_template')
        self.multiple = QLineEdit(); self.multiple.setObjectName('voice.multiple_template')
        form.addRow('单人驻守模板', self.single); form.addRow('多人驻守模板', self.multiple)
        help_text = QLabel('占位符：{player} 玩家名、{power} 按百万四舍五入的中文战力（自带单位，不含战旗）、{place} 建筑名、{number} 编号。\n'
                           '例如 1234.5 万播报“一千两百万”；Qwen / Windows / Edge 流式直接播报整句，无需预生成。')
        help_text.setWordWrap(True); layout.addWidget(help_text)
        controls = QHBoxLayout(); layout.addLayout(controls)
        self.save_button = QPushButton('保存语音配置'); self.generate_button = QPushButton('拉取本阴司成员并预生成')
        self.stop_button = QPushButton('停止测试 / 预生成'); self.stop_button.setEnabled(False)
        controls.addWidget(self.save_button); controls.addWidget(self.generate_button); controls.addWidget(self.stop_button)
        hint = QLabel('预生成仅用于 Edge 缓存模式：固定语句、成员姓名（按玩家 ID 绑定）、地点名及数字单位；已有片段复用。\n'
                      '缓存按音色、音调、语速分别保存；改变这些参数需要新缓存，改变输出设备不影响缓存。\n'
                      '仅缺失片段会联网生成，间隔至少 4 秒；中止后可以继续补全。')
        hint.setWordWrap(True); layout.addWidget(hint)
        self.cache_hint = hint
        self.qwen_rows = (server_row, self.qwen_speaker, self.qwen_instruction, self.qwen_mode, self.sampling_hint)
        self.edge_rows = (self.voice, self.pitch, self.rate)
        self.windows_rows = (self.windows_voice, self.windows_rate)
        test = QGroupBox('测试播报'); layout.addWidget(test); test_form = QFormLayout(test)
        self.player = QComboBox(); self.player.setEditable(True); self.player.addItem('测试玩家', 'test')
        self.test_power = QLineEdit('12345.6')
        self.place = QLineEdit('金鼎'); self.number = QSpinBox(); self.number.setRange(1, 9999); self.number.setValue(6)
        self.multi = QCheckBox('模拟多人驻守（播报地点和编号）')
        self.preview = QLineEdit(); self.preview.setReadOnly(True)
        self.test_button = QPushButton('按模板测试播报')
        self.roster_test_button = QPushButton('按模板轮播本阴司成员')
        self.roster_test_button.setToolTip('读取本阴司完整名单，逐人替换模板中的玩家名；使用当前测试战力、建筑和单人/多人设置。')
        test_form.addRow('提醒玩家', self.player); test_form.addRow('敌方基础战力（万）', self.test_power)
        test_form.addRow('目标建筑', self.place); test_form.addRow('目标编号', self.number)
        test_form.addRow(self.multi); test_form.addRow('实际播报内容', self.preview); test_form.addRow(self.test_button)
        test_form.addRow(self.roster_test_button)
        self.status = QLabel('语音辅助默认关闭，请在血月战场中开启。'); self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText); layout.addWidget(self.status); layout.addStretch()
        self.refresh_button.clicked.connect(self.refresh)
        self.voice.currentTextChanged.connect(self._preset)
        self.save_button.clicked.connect(self.save)
        self.generate_button.clicked.connect(lambda: self._request('generate'))
        self.test_button.clicked.connect(lambda: self._request('test'))
        self.roster_test_button.clicked.connect(lambda: self._request('test_roster'))
        self.check_button.clicked.connect(lambda: self._request('check'))
        self.engine.currentIndexChanged.connect(self._engine_changed)
        self.qwen_mode.currentIndexChanged.connect(self._engine_changed)
        self.fallback.toggled.connect(self._engine_changed)
        self.stop_button.clicked.connect(lambda: self.requested.emit('stop', {}))
        for widget in (self.single, self.multiple, self.test_power, self.place):
            widget.textChanged.connect(self.update_preview)
        self.player.editTextChanged.connect(self.update_preview)
        self.number.valueChanged.connect(self.update_preview); self.multi.toggled.connect(self.update_preview)
        store.changed.connect(self.sync)
        self.sync(store.snapshot()); self.refresh(); self.update_preview()

    def _preset(self, label):
        _, pitch, rate = VOICES[label]
        self.pitch.setValue(pitch); self.rate.setValue(rate)

    def values(self):
        return dict(output_device=self.device.currentData() or 'CABLE Input',
                    engine=self.engine.currentData(), server_url=self.server_url.text().strip(),
                    windows_fallback=self.fallback.isChecked(), windows_voice=self.windows_voice.currentData(),
                    windows_rate=self.windows_rate.value(), qwen_speaker=self.qwen_speaker.currentText(),
                    qwen_instruction=self.qwen_instruction.text(), first_audio_timeout=self.first_timeout.value(),
                    qwen_temperature=self.qwen_temperature.value(), qwen_top_p=self.qwen_top_p.value(),
                    qwen_do_sample=self.qwen_mode.currentData(),
                    voice=VOICES[self.voice.currentText()][0], pitch=self.pitch.value(), rate=self.rate.value(),
                    single_template=self.single.text(), multiple_template=self.multiple.text())

    def test_event(self):
        from decimal import Decimal
        power = Decimal(self.test_power.text())
        if not power.is_finite() or not 0 <= power < Decimal('1000000000000'):
            raise ValueError('请输入有效的万战力数值')
        index = self.player.currentIndex()
        known = index >= 0 and self.player.currentText() == self.player.itemText(index)
        return dict(player_id=self.player.itemData(index) if known else 'test', player_name=self.player.currentText(),
                    power=str(power * 10000), place_name=self.place.text(), place_number=self.number.value(),
                    friendly_count=2 if self.multi.isChecked() else 1)

    def update_preview(self, *_):
        try:
            _, text = alert_fragments(self.test_event(), self.values())
            self.preview.setText(text)
        except (ValueError, ArithmeticError, KeyError):
            self.preview.setText('请检查模板或测试数值')

    def save(self):
        try:
            self.store.set_voice(self.values())
            self.set_status('语音配置已保存；Qwen / Windows / Edge 流式无需预生成')
            return True
        except (OSError, ValueError) as exc:
            self.set_status('保存失败：' + str(exc))
            return False

    def _request(self, op):
        try:
            args = self.test_event() if op in ('test', 'test_roster') else {}
            if self.save():
                self.requested.emit(op, args)
        except (ValueError, ArithmeticError) as exc:
            self.set_status('测试输入无效：' + str(exc))

    def sync(self, state):
        config = state['voice']
        # Other pages also emit the shared store signal. Preserve draft input
        # and avoid rebuilding the form when the voice section did not change.
        if config == self._synced_voice:
            return
        updates = self.updatesEnabled()
        self.setUpdatesEnabled(False)
        try:
            with ExitStack() as stack:
                for widget in (self.qwen_mode, self.fallback, self.single, self.multiple):
                    stack.enter_context(QSignalBlocker(widget))
                self._sync_values(state)
            self._synced_voice = copy.deepcopy(config)
        finally:
            self.setUpdatesEnabled(updates)

    def _sync_values(self, state):
        config = state['voice']
        with QSignalBlocker(self.engine):
            self.engine.setCurrentIndex(self.engine.findData(config['engine']))
        self.server_url.setText(config['server_url'])
        self.qwen_speaker.setCurrentText(config['qwen_speaker'])
        self.qwen_instruction.setText(config['qwen_instruction'])
        self.qwen_mode.setCurrentIndex(self.qwen_mode.findData(config['qwen_do_sample']))
        self.qwen_temperature.setValue(config['qwen_temperature'])
        self.qwen_top_p.setValue(config['qwen_top_p'])
        self.fallback.setChecked(config['windows_fallback'])
        self.windows_voice.setCurrentIndex(self.windows_voice.findData(config['windows_voice']))
        self.windows_rate.setValue(config['windows_rate'])
        self.first_timeout.setValue(config['first_audio_timeout'])
        with QSignalBlocker(self.device):
            index = self.device.findData(config['output_device'])
            if index < 0:
                self.device.addItem(config['output_device'], config['output_device']); index = self.device.count()-1
            self.device.setCurrentIndex(index)
        # Preserve a selected preset when it shares the same underlying base voice.
        current = self.voice.currentText()
        matching = [label for label, spec in VOICES.items() if spec == (config['voice'], config['pitch'], config['rate'])]
        label = matching[0] if matching else next(label for label, spec in VOICES.items() if spec[0] == config['voice'])
        if current in matching:
            label = current
        with QSignalBlocker(self.voice):
            self.voice.setCurrentText(label)
        self.pitch.setValue(config['pitch']); self.rate.setValue(config['rate'])
        self.single.setText(config['single_template']); self.multiple.setText(config['multiple_template'])
        self.update_preview()
        self._engine_changed()

    def _engine_changed(self, *_):
        engine = self.engine.currentData()
        qwen = engine == 'qwen'
        fallback = engine in ('qwen', 'edge_stream')
        sampled = self.qwen_mode.currentData() is True
        for row in self.qwen_rows:
            self.form.setRowVisible(row, qwen)
        for row in self.edge_rows:
            self.form.setRowVisible(row, engine in ('edge_stream', 'edge_cache'))
        for row in self.windows_rows:
            visible = engine == 'windows' or (fallback and self.fallback.isChecked())
            self.form.setRowVisible(row, visible)
            row.setEnabled(not self._busy and visible)
        self.form.setRowVisible(self.fallback, fallback)
        self.fallback.setEnabled(not self._busy and fallback)
        self.form.setRowVisible(self.first_timeout, fallback)
        self.first_timeout.setEnabled(not self._busy and fallback)
        for widget in (self.server_url, self.qwen_speaker, self.qwen_instruction, self.qwen_mode):
            widget.setEnabled(not self._busy and engine == 'qwen')
        for widget in (self.qwen_temperature, self.qwen_top_p):
            self.form.setRowVisible(widget, qwen and sampled)
            widget.setEnabled(not self._busy and qwen and sampled)
        self.sampling_hint.setText('默认 temperature 0.90 / top_p 1.00；可先将 temperature 调到 0.60 对比语气。' if sampled else
            '稳定模式同时关闭 Talker 与 Predictor 的随机采样。切换模式后的首条语音需要更新加速图，后续复用；不同文字仍会有不同语调。')
        for widget in (self.voice, self.pitch, self.rate):
            widget.setEnabled(not self._busy and engine in ('edge_stream', 'edge_cache'))
        self.check_button.setEnabled(not self._busy and engine == 'qwen')
        self.generate_button.setEnabled(not self._busy and engine == 'edge_cache')
        self.generate_button.setVisible(engine == 'edge_cache')
        self.cache_hint.setVisible(engine == 'edge_cache')
        self.stop_button.setText('停止测试 / 预生成' if engine == 'edge_cache' else '停止测试')

    def refresh(self):
        if self._device_scan is not None:
            return
        job = _DeviceScan()
        self._device_scan = job
        self.refresh_button.setEnabled(False)
        self.refresh_button.setText('扫描设备中…')
        job.signals.finished.connect(self._devices_ready)
        QThreadPool.globalInstance().start(job)

    @Slot(object, object)
    def _devices_ready(self, devices, error):
        self._device_scan = None
        self.refresh_button.setText('刷新设备')
        self.refresh_button.setEnabled(not self._busy)
        if error:
            self.set_status('读取播放设备失败：' + error)
            return
        # The user may change the selection while scanning; retain the latest.
        selected = self.device.currentData() or self.store.snapshot()['voice']['output_device']
        with QSignalBlocker(self.device):
            self.device.clear(); self.device.addItem('CABLE Input（自动匹配虚拟声卡）', 'CABLE Input')
            for item in devices:
                self.device.addItem(item['label'], item['label'])
            index = self.device.findData(selected)
            if index < 0:
                self.device.addItem(selected + '（当前不可用）', selected); index = self.device.count()-1
            self.device.setCurrentIndex(index)

    def set_roster(self, members):
        self.player.clear()
        for member in members:
            self.player.addItem(member['name'], str(member['id']))
        self.update_preview()

    def set_status(self, text):
        self.status.setText(text)

    def set_busy(self, busy):
        self._busy = busy
        for button in (self.save_button, self.generate_button, self.test_button, self.roster_test_button,
                       self.refresh_button, self.check_button):
            button.setEnabled(not busy)
        for widget in (self.engine, self.device, self.windows_voice, self.windows_rate, self.first_timeout,
                       self.fallback, self.single, self.multiple):
            widget.setEnabled(not busy)
        self._engine_changed()
        self.refresh_button.setEnabled(not busy and self._device_scan is None)
        self.stop_button.setEnabled(busy)
