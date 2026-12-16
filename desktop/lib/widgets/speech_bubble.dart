import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:skyfall_desktop/models/hud_models.dart';

class SpeechBubble extends StatefulWidget {
  const SpeechBubble({
    super.key,
    required this.state,
    required this.activeWindow,
    required this.processName,
    required this.result,
    required this.errorMessage,
    this.streamingText = '',
    this.streamingThinking = '',
    this.liveTranscript = '',
    this.isThinking = false,
    this.activeProvider = 'ollama',
    this.activeModel = '',
    required this.onClose,
    required this.onSubmitText,
    this.onFollowupText,
    required this.onStartVoice,
    required this.onApproveAction,
    required this.onRejectAction,
    required this.onSaveNote,
    required this.onExpandNote,
  });

  final HudState state;
  final String activeWindow;
  final String processName;
  final HudTurnResult? result;
  final String errorMessage;
  final String streamingText;
  final String streamingThinking;
  final String liveTranscript;
  final bool isThinking;
  final String activeProvider;
  final String activeModel;
  final VoidCallback onClose;
  final void Function(String prompt, bool saveNote) onSubmitText;
  final void Function(String prompt)? onFollowupText;
  final VoidCallback onStartVoice;
  final void Function(String actionId) onApproveAction;
  final void Function(String actionId) onRejectAction;
  final VoidCallback onSaveNote;
  final VoidCallback onExpandNote;

  @override
  State<SpeechBubble> createState() => _SpeechBubbleState();
}

class _SpeechBubbleState extends State<SpeechBubble> {
  final TextEditingController _textController = TextEditingController();
  final TextEditingController _followupController = TextEditingController();
  final _StickyScrollTracker _streamScroll = _StickyScrollTracker();
  final _StickyScrollTracker _thinkingScroll = _StickyScrollTracker();
  final ScrollController _readyScrollController = ScrollController();
  final Set<String> _executingActionIds = <String>{};
  bool _saveNote = false;
  bool _copied = false;
  bool _showThinking = false;

  @override
  void didUpdateWidget(covariant SpeechBubble oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.result != widget.result ||
        (oldWidget.state != widget.state &&
            (widget.state == HudState.analyzing ||
                widget.state == HudState.textInput))) {
      _executingActionIds.clear();
      _showThinking = false;
    } else if (widget.result != null) {
      for (final act in widget.result!.pendingActions) {
        if (act.resolvedStatus != null) {
          _executingActionIds.remove(act.id);
        }
      }
    }

    if (oldWidget.state != widget.state &&
        (widget.state == HudState.analyzing ||
            widget.state == HudState.textInput)) {
      _streamScroll.reset();
      _thinkingScroll.reset();
    } else if (oldWidget.state == HudState.analyzing &&
        widget.state == HudState.ready) {
      final wasSticky = _streamScroll.stickToBottom;
      final savedOffset = _streamScroll.controller.hasClients
          ? _streamScroll.controller.offset
          : 0.0;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!_readyScrollController.hasClients) return;
        final maxExtent = _readyScrollController.position.maxScrollExtent;
        final target =
            wasSticky ? maxExtent : savedOffset.clamp(0.0, maxExtent);
        _readyScrollController.jumpTo(target);
      });
    } else if (widget.state == HudState.ready &&
        oldWidget.result != widget.result) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (_readyScrollController.hasClients) {
          _readyScrollController.jumpTo(0);
        }
      });
    }

    if (widget.state == HudState.analyzing &&
        widget.streamingThinking.length > oldWidget.streamingThinking.length) {
      _thinkingScroll.scheduleScrollToBottom();
    }
    if (widget.state == HudState.analyzing &&
        widget.streamingText.length > oldWidget.streamingText.length) {
      _streamScroll.scheduleScrollToBottom();
    }
  }

  @override
  void dispose() {
    _textController.dispose();
    _followupController.dispose();
    _streamScroll.dispose();
    _thinkingScroll.dispose();
    _readyScrollController.dispose();
    super.dispose();
  }

  Future<void> _copyAnswer(String text) async {
    await Clipboard.setData(ClipboardData(text: text));
    if (!mounted) return;
    setState(() => _copied = true);
    Future.delayed(const Duration(seconds: 2), () {
      if (mounted) setState(() => _copied = false);
    });
  }

  MarkdownStyleSheet _bubbleMarkdownStyle() {
    return MarkdownStyleSheet(
      p: const TextStyle(
        color: Color(0xFFF1F5F9),
        fontSize: 13,
        height: 1.42,
      ),
      strong: const TextStyle(
        color: Color(0xFFFFFFFF),
        fontWeight: FontWeight.w700,
      ),
      h1: const TextStyle(
        color: Color(0xFFF8FAFC),
        fontSize: 15.5,
        fontWeight: FontWeight.w700,
      ),
      h2: const TextStyle(
        color: Color(0xFF38BDF8),
        fontSize: 14,
        fontWeight: FontWeight.w600,
      ),
      h3: const TextStyle(
        color: Color(0xFF67E8F9),
        fontSize: 13.5,
        fontWeight: FontWeight.w600,
      ),
      code: const TextStyle(
        color: Color(0xFF67E8F9),
        backgroundColor: Color(0xFF1E293B),
        fontFamily: 'Consolas',
        fontSize: 12,
      ),
      codeblockDecoration: BoxDecoration(
        color: const Color(0xFF020617),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: const Color(0x22FFFFFF)),
      ),
      listBullet: const TextStyle(color: Color(0xFF22D3EE)),
    );
  }

  @override
  Widget build(BuildContext context) {
    return ConstrainedBox(
      constraints: const BoxConstraints(
        maxWidth: 368,
        minWidth: 260,
        maxHeight: 360,
        minHeight: 120,
      ),
      child: Container(
        decoration: BoxDecoration(
          color: const Color(0xF00F172A),
          borderRadius: BorderRadius.circular(18),
          border: Border.all(
            color: widget.state == HudState.privacyBlocked
                ? const Color(0x88F59E0B)
                : widget.state == HudState.error
                    ? const Color(0x88EF4444)
                    : const Color(0x4438BDF8),
          ),
          boxShadow: const [
            BoxShadow(
              color: Color(0x66000000),
              blurRadius: 20,
              offset: Offset(0, 8),
            ),
          ],
        ),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 10, 14, 10),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _buildHeader(),
              const SizedBox(height: 8),
              if (widget.state == HudState.textInput) _buildTextInputBody(),
              if (widget.state == HudState.analyzing)
                Flexible(child: _buildAnalyzingBody()),
              if (widget.state == HudState.ready && widget.result != null)
                Flexible(child: _buildReadyBody(widget.result!)),
              if (widget.state == HudState.privacyBlocked ||
                  widget.state == HudState.error)
                _buildAlertBody(),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildHeader() {
    final res = widget.state == HudState.ready ? widget.result : null;
    final provider = res?.provider ?? widget.activeProvider;
    final model = res?.model ?? widget.activeModel;
    final isCloud = provider == 'gemini';
    final badgeText = switch (widget.state) {
      HudState.textInput => 'SKYFALL · TEXTO',
      HudState.privacyBlocked => 'PRIVACIDADE',
      HudState.error => 'ERRO',
      HudState.analyzing => model.isNotEmpty
          ? '${isCloud ? 'CLOUD' : 'LOCAL'} · $model'
          : 'ANALISANDO',
      _ when res != null =>
        '${isCloud ? 'CLOUD' : 'LOCAL'} · ${res.model}${res.escalatedFromLocal ? ' (escalado)' : ''}',
      _ => 'SKYFALL',
    };

    final badgeColor = switch (widget.state) {
      HudState.privacyBlocked => const Color(0xFFF59E0B),
      HudState.error => const Color(0xFFEF4444),
      _ when isCloud => const Color(0xFFA78BFA),
      _ => const Color(0xFF22D3EE),
    };

    return Row(
      children: [
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
          decoration: BoxDecoration(
            color: badgeColor.withValues(alpha: 0.14),
            borderRadius: BorderRadius.circular(999),
            border: Border.all(color: badgeColor.withValues(alpha: 0.4)),
          ),
          child: Text(
            badgeText,
            style: TextStyle(
              color: badgeColor,
              fontSize: 10.5,
              fontWeight: FontWeight.w600,
              letterSpacing: 0.3,
            ),
          ),
        ),
        const SizedBox(width: 8),
        Expanded(
          child: Text(
            widget.processName.isNotEmpty && widget.processName != '-'
                ? widget.processName
                : widget.activeWindow,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 11),
          ),
        ),
        InkWell(
          onTap: widget.onClose,
          borderRadius: BorderRadius.circular(12),
          child: const Padding(
            padding: EdgeInsets.all(2),
            child: Icon(Icons.close, size: 16, color: Color(0xFF94A3B8)),
          ),
        ),
      ],
    );
  }

  Widget _buildThinkingSection(String text, {required bool isLive}) {
    if (text.trim().isEmpty) return const SizedBox.shrink();
    final expanded = isLive || _showThinking;
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: const Color(0x661E293B),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: const Color(0x2638BDF8)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          InkWell(
            onTap: isLive
                ? null
                : () => setState(() => _showThinking = !_showThinking),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                if (isLive) ...[
                  const SizedBox(
                    width: 11,
                    height: 11,
                    child: CircularProgressIndicator(
                      strokeWidth: 1.8,
                      color: Color(0xFF38BDF8),
                    ),
                  ),
                  const SizedBox(width: 6),
                ] else
                  Icon(
                    expanded
                        ? Icons.expand_less_rounded
                        : Icons.psychology_alt_outlined,
                    size: 14,
                    color: const Color(0xFF38BDF8),
                  ),
                const SizedBox(width: 5),
                Text(
                  isLive
                      ? 'Pensando...'
                      : (expanded ? 'Ocultar raciocínio' : 'Ver raciocínio'),
                  style: const TextStyle(
                    color: Color(0xFF7DD3FC),
                    fontSize: 11,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ],
            ),
          ),
          if (expanded) ...[
            const SizedBox(height: 6),
            ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 84),
              child: NotificationListener<ScrollNotification>(
                onNotification:
                    isLive ? _thinkingScroll.handleNotification : null,
                child: SingleChildScrollView(
                  controller: isLive ? _thinkingScroll.controller : null,
                  child: SelectableText(
                    text,
                    style: const TextStyle(
                      color: Color(0xFF94A3B8),
                      fontSize: 11,
                      height: 1.35,
                    ),
                  ),
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildAnalyzingBody() {
    final liveOnly = widget.streamingText.isEmpty;
    return NotificationListener<ScrollNotification>(
      onNotification: _streamScroll.handleNotification,
      child: SingleChildScrollView(
        controller: _streamScroll.controller,
        child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (widget.liveTranscript.trim().isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Text(
                '“${widget.liveTranscript}”',
                style: const TextStyle(
                  color: Color(0xFF94A3B8),
                  fontSize: 11.5,
                  fontStyle: FontStyle.italic,
                ),
              ),
            ),
          if (widget.streamingThinking.isNotEmpty)
            _buildThinkingSection(widget.streamingThinking, isLive: liveOnly),
          if (widget.streamingText.isNotEmpty)
            MarkdownBody(
              data: widget.streamingText,
              selectable: true,
              styleSheet: _bubbleMarkdownStyle(),
            )
          else if (widget.streamingThinking.isEmpty)
            Row(
              children: [
                const SizedBox(
                  width: 14,
                  height: 14,
                  child: CircularProgressIndicator(
                    strokeWidth: 2,
                    color: Color(0xFF22D3EE),
                  ),
                ),
                const SizedBox(width: 8),
                Text(
                  widget.isThinking ? 'Raciocinando...' : 'Analisando tela...',
                  style: const TextStyle(
                    color: Color(0xFFCBD5E1),
                    fontSize: 12.5,
                  ),
                ),
              ],
            ),
        ],
      ),
      ),
    );
  }

  Widget _buildTextInputBody() {
    void submit() {
      widget.onSubmitText(_textController.text.trim(), _saveNote);
    }

    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        TextField(
          controller: _textController,
          autofocus: true,
          maxLines: 3,
          minLines: 1,
          style: const TextStyle(color: Color(0xFFF8FAFC), fontSize: 13),
          textInputAction: TextInputAction.send,
          onSubmitted: (_) => submit(),
          decoration: InputDecoration(
            hintText: 'Pergunte sobre a tela ou peça uma nota...',
            hintStyle: const TextStyle(color: Color(0xFF64748B), fontSize: 12.5),
            filled: true,
            fillColor: const Color(0xFF1E293B),
            contentPadding:
                const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(12),
              borderSide: BorderSide.none,
            ),
          ),
        ),
        const SizedBox(height: 8),
        Row(
          children: [
            InkWell(
              onTap: () => setState(() => _saveNote = !_saveNote),
              borderRadius: BorderRadius.circular(8),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  SizedBox(
                    width: 18,
                    height: 18,
                    child: Checkbox(
                      value: _saveNote,
                      onChanged: (v) => setState(() => _saveNote = v ?? false),
                      activeColor: const Color(0xFF22D3EE),
                      side: const BorderSide(color: Color(0xFF64748B)),
                    ),
                  ),
                  const SizedBox(width: 6),
                  const Text(
                    'Salvar nota',
                    style: TextStyle(color: Color(0xFFCBD5E1), fontSize: 11.5),
                  ),
                ],
              ),
            ),
            const Spacer(),
            IconButton(
              onPressed: widget.onStartVoice,
              tooltip: 'Usar voz',
              icon: const Icon(Icons.mic_none_rounded,
                  size: 18, color: Color(0xFF22D3EE)),
              visualDensity: VisualDensity.compact,
            ),
            const SizedBox(width: 4),
            FilledButton(
              onPressed: submit,
              style: FilledButton.styleFrom(
                backgroundColor: const Color(0xFF06B6D4),
                foregroundColor: const Color(0xFF082F49),
                padding:
                    const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                minimumSize: Size.zero,
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
              ),
              child: const Text(
                'Enviar',
                style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
              ),
            ),
          ],
        ),
      ],
    );
  }

  Widget _buildReadyBody(HudTurnResult res) {
    void submitFollowup() {
      final text = _followupController.text.trim();
      if (text.isEmpty || widget.onFollowupText == null) return;
      _followupController.clear();
      widget.onFollowupText!(text);
    }

    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (res.transcribedPrompt != null &&
            res.transcribedPrompt!.trim().isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Text(
              '“${res.transcribedPrompt}”',
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                color: Color(0xFF94A3B8),
                fontSize: 11.5,
                fontStyle: FontStyle.italic,
              ),
            ),
          ),
        Flexible(
          child: SingleChildScrollView(
            controller: _readyScrollController,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (res.thinkingText.trim().isNotEmpty)
                  _buildThinkingSection(res.thinkingText, isLive: false),
                MarkdownBody(
                  data: res.answer,
                  selectable: true,
                  styleSheet: _bubbleMarkdownStyle(),
                ),
                if (res.pendingActions.isNotEmpty) ...[
                  const SizedBox(height: 10),
                  ...res.pendingActions.map(_buildActionCard),
                ],
                if (res.actionResults.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  ...res.actionResults.map(
                    (item) => Padding(
                      padding: const EdgeInsets.only(bottom: 3),
                      child: Text(
                        '• ${item.type}: ${item.status}',
                        style: const TextStyle(
                            color: Color(0xFF94A3B8), fontSize: 11),
                      ),
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
        if (widget.onFollowupText != null) ...[
          const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _followupController,
                  style: const TextStyle(color: Color(0xFFF8FAFC), fontSize: 12),
                  textInputAction: TextInputAction.send,
                  onSubmitted: (_) => submitFollowup(),
                  decoration: InputDecoration(
                    hintText: 'Continuar sobre esta tela...',
                    hintStyle:
                        const TextStyle(color: Color(0xFF64748B), fontSize: 11.5),
                    filled: true,
                    fillColor: const Color(0xFF1E293B),
                    isDense: true,
                    contentPadding:
                        const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                    border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(10),
                      borderSide: BorderSide.none,
                    ),
                  ),
                ),
              ),
              const SizedBox(width: 6),
              IconButton(
                onPressed: submitFollowup,
                tooltip: 'Enviar follow-up',
                icon: const Icon(Icons.send_rounded,
                    size: 16, color: Color(0xFF22D3EE)),
                visualDensity: VisualDensity.compact,
              ),
            ],
          ),
        ],
        const SizedBox(height: 8),
        const Divider(height: 1, color: Color(0x22FFFFFF)),
        const SizedBox(height: 6),
        Row(
          children: [
            _FooterButton(
              icon: _copied ? Icons.check_rounded : Icons.copy_rounded,
              label: _copied ? 'Copiado' : 'Copiar',
              onTap: () => _copyAnswer(res.answer),
            ),
            const SizedBox(width: 8),
            if (res.note != null)
              _FooterButton(
                icon: Icons.article_outlined,
                label: 'Expandir nota',
                accent: true,
                onTap: widget.onExpandNote,
              )
            else if (res.canSaveNote)
              _FooterButton(
                icon: Icons.bookmark_add_outlined,
                label: 'Salvar nota',
                onTap: widget.onSaveNote,
              ),
          ],
        ),
      ],
    );
  }

  Widget _buildActionCard(PendingActionItem action) {
    final resolved = action.resolvedStatus != null;
    final inFlight = _executingActionIds.contains(action.id);
    return Container(
      margin: const EdgeInsets.only(bottom: 6),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: const Color(0xFF1E293B),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: resolved
              ? const Color(0x3394A3B8)
              : const Color(0x6622D3EE),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            'Ação sugerida: ${action.type}',
            style: const TextStyle(
              color: Color(0xFF38BDF8),
              fontSize: 11.5,
              fontWeight: FontWeight.w600,
            ),
          ),
          if (action.reason.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                action.reason,
                style: const TextStyle(color: Color(0xFFCBD5E1), fontSize: 11.5),
              ),
            ),
          if (action.params.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                action.params.toString(),
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 10.5),
              ),
            ),
          const SizedBox(height: 6),
          if (!resolved)
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                TextButton(
                  onPressed: inFlight
                      ? null
                      : () {
                          setState(() => _executingActionIds.add(action.id));
                          widget.onRejectAction(action.id);
                        },
                  style: TextButton.styleFrom(
                    foregroundColor: const Color(0xFF94A3B8),
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                    minimumSize: Size.zero,
                    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  ),
                  child: const Text('Recusar', style: TextStyle(fontSize: 11.5)),
                ),
                const SizedBox(width: 6),
                FilledButton(
                  onPressed: inFlight
                      ? null
                      : () {
                          setState(() => _executingActionIds.add(action.id));
                          widget.onApproveAction(action.id);
                        },
                  style: FilledButton.styleFrom(
                    backgroundColor: const Color(0xFF22D3EE),
                    foregroundColor: const Color(0xFF082F49),
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                    minimumSize: Size.zero,
                    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  ),
                  child: Text(
                    inFlight ? 'Executando...' : 'Aprovar',
                    style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.w700),
                  ),
                ),
              ],
            )
          else
            Text(
              action.executed == true
                  ? 'Executado (${action.resolvedStatus})'
                  : 'Status: ${action.resolvedStatus}',
              style: TextStyle(
                color: action.executed == true
                    ? const Color(0xFF34D399)
                    : const Color(0xFF94A3B8),
                fontSize: 11,
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildAlertBody() {
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          widget.errorMessage,
          style: const TextStyle(color: Color(0xFFE2E8F0), fontSize: 12.5),
        ),
        const SizedBox(height: 10),
        Align(
          alignment: Alignment.centerRight,
          child: TextButton(
            onPressed: widget.onClose,
            child: const Text('Fechar', style: TextStyle(fontSize: 12)),
          ),
        ),
      ],
    );
  }
}

class _FooterButton extends StatelessWidget {
  const _FooterButton({
    required this.icon,
    required this.label,
    required this.onTap,
    this.accent = false,
  });

  final IconData icon;
  final String label;
  final VoidCallback onTap;
  final bool accent;

  @override
  Widget build(BuildContext context) {
    final fg = accent ? const Color(0xFF22D3EE) : const Color(0xFFCBD5E1);
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(8),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 5),
        decoration: BoxDecoration(
          color: accent
              ? const Color(0x1F22D3EE)
              : const Color(0x14FFFFFF),
          borderRadius: BorderRadius.circular(8),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 13.5, color: fg),
            const SizedBox(width: 5),
            Text(
              label,
              style: TextStyle(
                color: fg,
                fontSize: 11.5,
                fontWeight: FontWeight.w500,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _StickyScrollTracker {
  final ScrollController controller = ScrollController();
  bool stickToBottom = true;
  bool _programmaticJump = false;

  void reset() {
    stickToBottom = true;
  }

  bool handleNotification(ScrollNotification notification) {
    if (_programmaticJump || notification.depth != 0) return false;
    if (notification is ScrollUpdateNotification) {
      final delta = notification.scrollDelta;
      if (delta != null && delta < 0) {
        stickToBottom = false;
      } else {
        final metrics = notification.metrics;
        stickToBottom = (metrics.maxScrollExtent - metrics.pixels) <= 12.0;
      }
    } else if (notification is OverscrollNotification &&
        notification.overscroll > 0) {
      stickToBottom = true;
    }
    return false;
  }

  void scheduleScrollToBottom() {
    if (!stickToBottom) return;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!stickToBottom || !controller.hasClients) return;
      _programmaticJump = true;
      try {
        controller.jumpTo(controller.position.maxScrollExtent);
      } finally {
        _programmaticJump = false;
      }
    });
  }

  void dispose() {
    controller.dispose();
  }
}
