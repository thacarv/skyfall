import 'dart:async';
import 'dart:convert';
import 'dart:io';

class SkyfallWsClient {
  SkyfallWsClient({
    required this.wsUrl,
    required this.token,
    required this.onMessage,
    this.onShutdown,
  });

  final String wsUrl;
  final String token;
  final void Function(Map<String, dynamic> payload) onMessage;
  final void Function()? onShutdown;

  WebSocket? _socket;
  bool _disposed = false;
  int _consecutiveAuthFailures = 0;

  Future<void> connectLoop() async {
    while (!_disposed) {
      try {
        final ws = await WebSocket.connect(wsUrl);
        if (_disposed) {
          await ws.close();
          return;
        }
        _socket = ws;
        ws.add(jsonEncode({'type': 'auth', 'token': token}));

        var receivedValidMessage = false;
        await for (final raw in ws) {
          if (raw is! String) continue;
          final decoded = jsonDecode(raw);
          if (decoded is! Map) continue;
          receivedValidMessage = true;
          _consecutiveAuthFailures = 0;
          final map = Map<String, dynamic>.from(decoded);
          if (map['type'] == 'shutdown') {
            _disposed = true;
            onShutdown?.call();
            return;
          }
          onMessage(map);
        }

        if (!receivedValidMessage && ws.closeCode == 4001) {
          _consecutiveAuthFailures += 1;
          if (_consecutiveAuthFailures >= 3) {
            _disposed = true;
            onShutdown?.call();
            return;
          }
        }
      } catch (_) {
        // Retry until Python backend is available.
      } finally {
        _socket = null;
      }
      if (!_disposed) {
        await Future<void>.delayed(const Duration(milliseconds: 1200));
      }
    }
  }

  void send(Map<String, dynamic> payload) {
    final ws = _socket;
    if (ws != null && ws.readyState == WebSocket.open) {
      ws.add(jsonEncode(payload));
    }
  }

  void sendHiddenAck() => send({'type': 'hidden_ack'});

  void sendCancel() => send({'type': 'cancel'});

  void sendSubmitText(String prompt, {bool saveNote = false}) => send({
        'type': 'submit_text',
        'prompt': prompt,
        'save_note': saveNote,
      });

  void sendFollowupText(String prompt, {bool saveNote = false}) => send({
        'type': 'followup_text',
        'prompt': prompt,
        'save_note': saveNote,
      });

  void sendStartVoice() => send({'type': 'start_voice'});

  void sendStopVoice({String prompt = ''}) => send({
        'type': 'stop_voice',
        'prompt': prompt,
      });

  void sendApproveAction(String actionId) =>
      send({'type': 'approve_action', 'action_id': actionId});

  void sendRejectAction(String actionId) =>
      send({'type': 'reject_action', 'action_id': actionId});

  void sendSaveNote() => send({'type': 'save_note'});

  void sendOpenHomeHub(String url) =>
      send({'type': 'open_home_hub', 'url': url});

  void sendOpenNotesDir() => send({'type': 'open_notes_dir'});

  Future<void> dispose() async {
    _disposed = true;
    await _socket?.close();
    _socket = null;
  }
}
