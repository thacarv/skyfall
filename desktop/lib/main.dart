import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:skyfall_desktop/models/hud_models.dart';
import 'package:skyfall_desktop/services/skyfall_ws_client.dart';
import 'package:skyfall_desktop/services/window_controller.dart';
import 'package:skyfall_desktop/widgets/note_reader_card.dart';
import 'package:skyfall_desktop/widgets/orb_widget.dart';
import 'package:skyfall_desktop/widgets/speech_bubble.dart';

String _readArgOrEnv(
  List<String> args,
  String prefix,
  String envKey,
  String fallback,
) {
  for (final arg in args) {
    if (arg.startsWith(prefix)) {
      return arg.substring(prefix.length);
    }
  }
  return Platform.environment[envKey] ?? fallback;
}

Future<void> main(List<String> args) async {
  WidgetsFlutterBinding.ensureInitialized();
  final wsUrl = _readArgOrEnv(
    args,
    '--ws-url=',
    'SKYFALL_UI_WS_URL',
    'ws://127.0.0.1:8766',
  );
  final token = _readArgOrEnv(args, '--token=', 'SKYFALL_UI_TOKEN', '');

  runApp(SkyfallHudApp(wsUrl: wsUrl, token: token));
}

class SkyfallHudApp extends StatelessWidget {
  const SkyfallHudApp({
    super.key,
    required this.wsUrl,
    required this.token,
  });

  final String wsUrl;
  final String token;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      theme: ThemeData.dark(useMaterial3: true),
      home: SkyfallHudHome(wsUrl: wsUrl, token: token),
    );
  }
}

class SkyfallHudHome extends StatefulWidget {
  const SkyfallHudHome({
    super.key,
    required this.wsUrl,
    required this.token,
  });

  final String wsUrl;
  final String token;

  @override
  State<SkyfallHudHome> createState() => _SkyfallHudHomeState();
}

class _SkyfallHudHomeState extends State<SkyfallHudHome> {
  late final SkyfallWindowController _windowController;
  late final SkyfallWsClient _wsClient;
  final FocusNode _keyboardFocusNode = FocusNode();

  HudState _state = HudState.idle;
  double _audioLevel = 0.0;
  String _activeWindow = '';
  String _processName = '';
  String _activeProvider = 'ollama';
  String _activeModel = '';
  String _liveTranscript = '';
  String _streamingText = '';
  String _streamingThinking = '';
  bool _isThinking = false;
  String _errorMessage = '';
  HudTurnResult? _turnResult;
  bool _noteExpanded = false;

  @override
  void initState() {
    super.initState();
    _wsClient = SkyfallWsClient(
      wsUrl: widget.wsUrl,
      token: widget.token,
      onMessage: _handleWsMessage,
      onShutdown: () => exit(0),
    );
    _windowController = SkyfallWindowController(
      onHiddenAck: _wsClient.sendHiddenAck,
    );

    unawaited(_boot());
  }

  Future<void> _boot() async {
    await _windowController.init();
    unawaited(_wsClient.connectLoop());
  }

  void _handleWsMessage(Map<String, dynamic> msg) {
    final type = (msg['type'] ?? '').toString();

    if (type == 'bring_to_front') {
      unawaited(_windowController.bringToFront());
      return;
    }

    if (type == 'audio_level') {
      final lvl = (msg['level'] as num?)?.toDouble() ?? 0.0;
      if (mounted && _state == HudState.listening) {
        setState(() => _audioLevel = lvl);
      }
      return;
    }

    if (type == 'transcribed') {
      final text = (msg['text'] ?? '').toString();
      if (mounted && _state == HudState.analyzing) {
        final hadContent = _hasAnalyzingBubbleContent;
        setState(() => _liveTranscript = text);
        if (!hadContent && _hasAnalyzingBubbleContent) {
          unawaited(_syncWindowMode());
        }
      }
      return;
    }

    if (type == 'thinking') {
      final active = msg['active'] == true;
      if (mounted && _state == HudState.analyzing) {
        final hadContent = _hasAnalyzingBubbleContent;
        setState(() => _isThinking = active);
        if (!hadContent && _hasAnalyzingBubbleContent) {
          unawaited(_syncWindowMode());
        }
      }
      return;
    }

    if (type == 'thinking_chunk') {
      final delta = (msg['delta'] ?? '').toString();
      if (mounted && _state == HudState.analyzing && delta.isNotEmpty) {
        final hadContent = _hasAnalyzingBubbleContent;
        setState(() {
          _isThinking = true;
          _streamingThinking += delta;
        });
        if (!hadContent && _hasAnalyzingBubbleContent) {
          unawaited(_syncWindowMode());
        }
      }
      return;
    }

    if (type == 'stream_chunk') {
      final delta = (msg['delta'] ?? '').toString();
      if (mounted && _state == HudState.analyzing && delta.isNotEmpty) {
        final hadContent = _hasAnalyzingBubbleContent;
        setState(() {
          _isThinking = false;
          _streamingText += delta;
        });
        if (!hadContent && _hasAnalyzingBubbleContent) {
          unawaited(_syncWindowMode());
        }
      }
      return;
    }

    if (type == 'action_update') {
      final actionId = (msg['action_id'] ?? '').toString();
      final res = _turnResult;
      if (res != null && mounted) {
        for (final act in res.pendingActions) {
          if (act.id == actionId) {
            act.executed = msg['executed'] == true;
            act.resolvedStatus = (msg['status'] ?? '').toString();
          }
        }
        setState(() {});
      }
      return;
    }

    if (type == 'note_saved') {
      final rawNote = msg['note'];
      final res = _turnResult;
      if (res != null && rawNote is Map && mounted) {
        setState(() {
          res.note = NoteViewData.fromJson(Map<String, dynamic>.from(rawNote));
          res.canSaveNote = false;
        });
      }
      return;
    }

    if (type != 'state') return;

    final nextState = HudState.fromWire((msg['state'] ?? 'idle').toString());
    if (!mounted) return;

    setState(() {
      _state = nextState;
      _activeWindow = (msg['active_window'] ?? _activeWindow).toString();
      _processName = (msg['process_name'] ?? _processName).toString();
      if (msg['provider'] != null) {
        _activeProvider = msg['provider'].toString();
      }
      if (msg['model'] != null) {
        _activeModel = msg['model'].toString();
      }

      if (nextState == HudState.idle) {
        _audioLevel = 0.0;
        _noteExpanded = false;
        _turnResult = null;
        _liveTranscript = '';
        _streamingText = '';
        _streamingThinking = '';
        _isThinking = false;
        _errorMessage = '';
      } else if (nextState == HudState.listening ||
          nextState == HudState.textInput) {
        _noteExpanded = false;
        _turnResult = null;
        _liveTranscript = '';
        _streamingText = '';
        _streamingThinking = '';
        _isThinking = false;
      } else if (nextState == HudState.analyzing) {
        _noteExpanded = false;
        _turnResult = null;
        _liveTranscript = (msg['prompt'] ?? '').toString();
        _streamingText = '';
        _streamingThinking = '';
        _isThinking = false;
      } else if (nextState == HudState.ready) {
        _isThinking = false;
        _turnResult = HudTurnResult.fromJson(msg);
      } else if (nextState == HudState.privacyBlocked ||
          nextState == HudState.error) {
        _isThinking = false;
        _errorMessage = (msg['message'] ?? 'Erro desconhecido').toString();
      }
    });

    unawaited(_syncWindowMode());
  }

  bool get _hasAnalyzingBubbleContent =>
      _liveTranscript.trim().isNotEmpty ||
      _streamingText.isNotEmpty ||
      _streamingThinking.isNotEmpty ||
      _isThinking;

  Future<void> _syncWindowMode() async {
    if (_noteExpanded && _turnResult?.note != null) {
      await _windowController.applyMode(
        HudWindowMode.noteExpanded,
        lowerOnBlur: true,
        focusWindow: true,
      );
      return;
    }

    switch (_state) {
      case HudState.idle:
        await _windowController.applyMode(
          HudWindowMode.hidden,
          lowerOnBlur: false,
        );
      case HudState.listening:
        await _windowController.applyMode(
          HudWindowMode.orb,
          lowerOnBlur: false,
        );
      case HudState.analyzing:
        await _windowController.applyMode(
          _hasAnalyzingBubbleContent ? HudWindowMode.bubble : HudWindowMode.orb,
          lowerOnBlur: false,
          focusWindow: false,
        );
      case HudState.textInput:
        await _windowController.applyMode(
          HudWindowMode.bubble,
          lowerOnBlur: true,
          focusWindow: true,
        );
      case HudState.ready:
      case HudState.privacyBlocked:
      case HudState.error:
        await _windowController.applyMode(
          HudWindowMode.bubble,
          lowerOnBlur: true,
          focusWindow: true,
        );
    }
  }

  @override
  void dispose() {
    _keyboardFocusNode.dispose();
    _windowController.dispose();
    unawaited(_wsClient.dispose());
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final showBubble = _state == HudState.textInput ||
        _state == HudState.ready ||
        _state == HudState.privacyBlocked ||
        _state == HudState.error ||
        (_state == HudState.analyzing && _hasAnalyzingBubbleContent);

    return Scaffold(
      backgroundColor: Colors.transparent,
      body: KeyboardListener(
        focusNode: _keyboardFocusNode,
        autofocus: true,
        onKeyEvent: (event) {
          if (event is KeyDownEvent &&
              event.logicalKey == LogicalKeyboardKey.escape) {
            _wsClient.sendCancel();
          }
        },
        child: _state == HudState.idle
            ? const SizedBox.shrink()
            : Align(
                alignment: Alignment.bottomRight,
                child: _noteExpanded && _turnResult?.note != null
                    ? NoteReaderCard(
                        note: _turnResult!.note!,
                        screenshotBytes: _turnResult?.screenshotBytes,
                        onBack: () {
                          setState(() => _noteExpanded = false);
                          unawaited(_syncWindowMode());
                        },
                        onClose: _wsClient.sendCancel,
                        onOpenNotesDir: _wsClient.sendOpenNotesDir,
                        onOpenHomeHub: _wsClient.sendOpenHomeHub,
                      )
                    : Row(
                        mainAxisSize: MainAxisSize.min,
                        crossAxisAlignment: CrossAxisAlignment.end,
                        children: [
                          if (showBubble) ...[
                            SpeechBubble(
                              state: _state,
                              activeWindow: _activeWindow,
                              processName: _processName,
                              result: _turnResult,
                              errorMessage: _errorMessage,
                              streamingText: _streamingText,
                              streamingThinking: _streamingThinking,
                              liveTranscript: _liveTranscript,
                              isThinking: _isThinking,
                              activeProvider: _activeProvider,
                              activeModel: _activeModel,
                              onClose: _wsClient.sendCancel,
                              onSubmitText: (prompt, saveNote) =>
                                  _wsClient.sendSubmitText(
                                prompt,
                                saveNote: saveNote,
                              ),
                              onFollowupText: (prompt) =>
                                  _wsClient.sendFollowupText(prompt),
                              onStartVoice: _wsClient.sendStartVoice,
                              onApproveAction: _wsClient.sendApproveAction,
                              onRejectAction: _wsClient.sendRejectAction,
                              onSaveNote: _wsClient.sendSaveNote,
                              onExpandNote: () {
                                setState(() => _noteExpanded = true);
                                unawaited(_syncWindowMode());
                              },
                            ),
                            const SizedBox(width: 8),
                          ],
                          SkyfallOrb(
                            state: _state,
                            audioLevel: _audioLevel,
                            onTap: () {
                              if (_state == HudState.listening) {
                                _wsClient.sendStopVoice();
                              } else {
                                unawaited(_windowController.bringToFront());
                              }
                            },
                            onSecondaryTap: _wsClient.sendCancel,
                          ),
                        ],
                      ),
              ),
      ),
    );
  }
}
