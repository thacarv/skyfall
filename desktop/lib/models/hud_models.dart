import 'dart:convert';
import 'dart:typed_data';

enum HudState {
  idle,
  listening,
  textInput,
  analyzing,
  ready,
  privacyBlocked,
  error;

  static HudState fromWire(String raw) {
    switch (raw) {
      case 'listening':
        return HudState.listening;
      case 'text_input':
        return HudState.textInput;
      case 'analyzing':
        return HudState.analyzing;
      case 'ready':
        return HudState.ready;
      case 'privacy_blocked':
        return HudState.privacyBlocked;
      case 'error':
        return HudState.error;
      default:
        return HudState.idle;
    }
  }
}

class PendingActionItem {
  PendingActionItem({
    required this.id,
    required this.type,
    required this.params,
    required this.reason,
    this.resolvedStatus,
    this.executed,
  });

  final String id;
  final String type;
  final Map<String, dynamic> params;
  final String reason;
  String? resolvedStatus;
  bool? executed;

  factory PendingActionItem.fromJson(Map<String, dynamic> json) {
    return PendingActionItem(
      id: (json['id'] ?? '').toString(),
      type: (json['type'] ?? '').toString(),
      params: Map<String, dynamic>.from((json['params'] as Map?) ?? {}),
      reason: (json['reason'] ?? '').toString(),
    );
  }
}

class ActionResultItem {
  ActionResultItem({
    required this.type,
    required this.executed,
    required this.status,
  });

  final String type;
  final bool executed;
  final String status;

  factory ActionResultItem.fromJson(Map<String, dynamic> json) {
    return ActionResultItem(
      type: (json['type'] ?? '').toString(),
      executed: json['executed'] == true,
      status: (json['status'] ?? '').toString(),
    );
  }
}

class NoteViewData {
  NoteViewData({
    required this.title,
    required this.markdownBody,
    required this.notePath,
    required this.screenshotPath,
    required this.homeHubUrl,
    required this.provider,
    required this.model,
    required this.activeWindow,
    required this.processName,
    required this.createdAt,
    required this.tags,
  });

  final String title;
  final String markdownBody;
  final String notePath;
  final String screenshotPath;
  final String homeHubUrl;
  final String provider;
  final String model;
  final String activeWindow;
  final String processName;
  final String createdAt;
  final List<String> tags;

  factory NoteViewData.fromJson(Map<String, dynamic> json) {
    final meta = Map<String, dynamic>.from((json['meta'] as Map?) ?? {});
    final rawTags = (meta['tags'] as List?) ?? const [];
    return NoteViewData(
      title: (json['title'] ?? 'Nota Visual').toString(),
      markdownBody: (json['markdown_body'] ?? '').toString(),
      notePath: (json['note_path'] ?? '').toString(),
      screenshotPath: (json['screenshot_path'] ?? '').toString(),
      homeHubUrl: (json['home_hub_url'] ?? '').toString(),
      provider: (meta['provider'] ?? '').toString(),
      model: (meta['model'] ?? '').toString(),
      activeWindow: (meta['active_window'] ?? '').toString(),
      processName: (meta['process_name'] ?? '').toString(),
      createdAt: (meta['created_at'] ?? '').toString(),
      tags: rawTags.map((e) => e.toString()).toList(),
    );
  }
}

class HudTurnResult {
  HudTurnResult({
    required this.provider,
    required this.model,
    required this.escalatedFromLocal,
    required this.transcribedPrompt,
    required this.answer,
    this.thinkingText = '',
    required this.activeWindow,
    required this.processName,
    required this.screenshotBytes,
    required this.note,
    required this.canSaveNote,
    required this.pendingActions,
    required this.actionResults,
  });

  final String provider;
  final String model;
  final bool escalatedFromLocal;
  final String? transcribedPrompt;
  final String answer;
  final String thinkingText;
  final String activeWindow;
  final String processName;
  final Uint8List? screenshotBytes;
  NoteViewData? note;
  bool canSaveNote;
  final List<PendingActionItem> pendingActions;
  final List<ActionResultItem> actionResults;

  factory HudTurnResult.fromJson(Map<String, dynamic> json) {
    final b64 = json['screenshot_base64'] as String?;
    Uint8List? bytes;
    if (b64 != null && b64.isNotEmpty) {
      try {
        bytes = base64Decode(b64);
      } catch (_) {
        bytes = null;
      }
    }

    final rawNote = json['note'];
    final rawPending = (json['pending_actions'] as List?) ?? const [];
    final rawResults = (json['action_results'] as List?) ?? const [];

    return HudTurnResult(
      provider: (json['provider'] ?? 'ollama').toString(),
      model: (json['model'] ?? '').toString(),
      escalatedFromLocal: json['escalated_from_local'] == true,
      transcribedPrompt: json['transcribed_prompt'] as String?,
      answer: (json['answer'] ?? '').toString(),
      thinkingText: (json['thinking_text'] ?? '').toString(),
      activeWindow: (json['active_window'] ?? 'Desktop').toString(),
      processName: (json['process_name'] ?? '-').toString(),
      screenshotBytes: bytes,
      note: rawNote is Map<String, dynamic>
          ? NoteViewData.fromJson(rawNote)
          : (rawNote is Map
              ? NoteViewData.fromJson(Map<String, dynamic>.from(rawNote))
              : null),
      canSaveNote: json['can_save_note'] == true,
      pendingActions: rawPending
          .whereType<Map>()
          .map((e) => PendingActionItem.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      actionResults: rawResults
          .whereType<Map>()
          .map((e) => ActionResultItem.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
    );
  }
}
