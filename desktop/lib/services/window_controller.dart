import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:screen_retriever/screen_retriever.dart';
import 'package:window_manager/window_manager.dart';

enum HudWindowMode {
  hidden,
  orb,
  bubble,
  noteExpanded,
}

class SkyfallWindowController with WindowListener {
  SkyfallWindowController({
    this.onHiddenAck,
  });

  static const MethodChannel _nativeChannel =
      MethodChannel('skyfall/window_native');

  final VoidCallback? onHiddenAck;

  HudWindowMode _mode = HudWindowMode.hidden;
  bool _lowerOnBlur = false;
  DateTime _ignoreBlurUntil = DateTime.fromMillisecondsSinceEpoch(0);
  bool _initialized = false;
  int _latestSeq = 0;
  Future<void> _queue = Future<void>.value();

  Future<void> init() async {
    if (_initialized) return;
    _initialized = true;
    await windowManager.ensureInitialized();
    windowManager.addListener(this);

    const options = WindowOptions(
      size: Size(116, 116),
      backgroundColor: Colors.transparent,
      skipTaskbar: true,
      titleBarStyle: TitleBarStyle.hidden,
      alwaysOnTop: true,
    );

    await windowManager.waitUntilReadyToShow(options, () async {
      await windowManager.setAsFrameless();
      await windowManager.setBackgroundColor(Colors.transparent);
      await windowManager.setHasShadow(false);
      await windowManager.setAlwaysOnTop(true);
      await windowManager.setSkipTaskbar(true);
      await windowManager.setResizable(false);
      await windowManager.hide();
    });
  }

  Future<Rect> _bottomRightBounds(Size targetSize) async {
    final display = await screenRetriever.getPrimaryDisplay();
    final origin = display.visiblePosition ?? Offset.zero;
    final visible = display.visibleSize ?? display.size;
    const margin = 20.0;

    final width = targetSize.width.clamp(100.0, visible.width - margin * 2);
    final height = targetSize.height.clamp(100.0, visible.height - margin * 2);
    final left = origin.dx + visible.width - width - margin;
    final top = origin.dy + visible.height - height - margin;
    return Rect.fromLTWH(left, top, width, height);
  }

  Future<void> _showInactive() async {
    try {
      await _nativeChannel.invokeMethod<void>('showInactive');
    } on MissingPluginException {
      await windowManager.show();
    }
  }

  Future<void> applyMode(
    HudWindowMode mode, {
    required bool lowerOnBlur,
    bool focusWindow = false,
  }) {
    if (_mode == mode && _lowerOnBlur == lowerOnBlur && !focusWindow) {
      return _queue;
    }
    final seq = ++_latestSeq;
    _queue = _queue.then((_) async {
      try {
        if (seq != _latestSeq) return;

        _lowerOnBlur = lowerOnBlur;
        _ignoreBlurUntil = DateTime.now().add(const Duration(milliseconds: 420));

        if (mode == HudWindowMode.hidden) {
          _mode = mode;
          await windowManager.hide();
          onHiddenAck?.call();
          return;
        }

        final size = switch (mode) {
          HudWindowMode.orb => const Size(116, 116),
          HudWindowMode.bubble => const Size(488, 390),
          HudWindowMode.noteExpanded => const Size(780, 580),
          HudWindowMode.hidden => const Size(116, 116),
        };

        final bounds = await _bottomRightBounds(size);
        if (seq != _latestSeq) return;

        final wasHidden = _mode == HudWindowMode.hidden;
        if (_mode != mode) {
          await windowManager.setBounds(bounds);
        }
        if (seq != _latestSeq) return;

        await windowManager.setAlwaysOnTop(true);
        _mode = mode;

        if (wasHidden) {
          await windowManager.setBackgroundColor(Colors.transparent);
          await windowManager.setHasShadow(false);
          await windowManager.setAlwaysOnTop(true);
          if (focusWindow) {
            await windowManager.show();
          } else {
            await _showInactive();
          }
        }
        if (seq != _latestSeq) return;

        if (focusWindow) {
          await windowManager.focus();
        }
      } catch (_) {
        // Keep queue alive even if a transient native Win32 call fails.
      }
    });
    return _queue;
  }

  Future<void> bringToFront() {
    final seq = ++_latestSeq;
    _queue = _queue.then((_) async {
      try {
        if (seq != _latestSeq || _mode == HudWindowMode.hidden) return;
        _ignoreBlurUntil = DateTime.now().add(const Duration(milliseconds: 420));
        await windowManager.setAlwaysOnTop(true);
        await windowManager.show();
        await windowManager.focus();
      } catch (_) {}
    });
    return _queue;
  }

  @override
  void onWindowBlur() {
    _queue = _queue.then((_) async {
      try {
        if (!_lowerOnBlur || _mode == HudWindowMode.hidden) return;
        if (DateTime.now().isBefore(_ignoreBlurUntil)) return;
        await windowManager.setAlwaysOnTop(false);
      } catch (_) {}
    });
  }

  void dispose() {
    windowManager.removeListener(this);
  }
}
