import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:markdown/markdown.dart' as md;
import 'package:skyfall_desktop/models/hud_models.dart';

class NoteReaderCard extends StatefulWidget {
  const NoteReaderCard({
    super.key,
    required this.note,
    required this.screenshotBytes,
    required this.onBack,
    required this.onClose,
    required this.onOpenNotesDir,
    required this.onOpenHomeHub,
  });

  final NoteViewData note;
  final Uint8List? screenshotBytes;
  final VoidCallback onBack;
  final VoidCallback onClose;
  final VoidCallback onOpenNotesDir;
  final void Function(String url) onOpenHomeHub;

  @override
  State<NoteReaderCard> createState() => _NoteReaderCardState();
}

class _NoteReaderCardState extends State<NoteReaderCard> {
  bool _zoomScreenshot = false;
  bool _copiedMd = false;

  Future<void> _copyMarkdown() async {
    await Clipboard.setData(ClipboardData(text: widget.note.markdownBody));
    if (!mounted) return;
    setState(() => _copiedMd = true);
    Future.delayed(const Duration(seconds: 2), () {
      if (mounted) setState(() => _copiedMd = false);
    });
  }

  @override
  Widget build(BuildContext context) {
    final note = widget.note;

    return ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 740, maxHeight: 540),
      child: Container(
        decoration: BoxDecoration(
          color: const Color(0xF50B1220),
          borderRadius: BorderRadius.circular(20),
          border: Border.all(color: const Color(0x4438BDF8)),
          boxShadow: const [
            BoxShadow(
              color: Color(0x88000000),
              blurRadius: 28,
              offset: Offset(0, 12),
            ),
          ],
        ),
        child: LayoutBuilder(
          builder: (context, constraints) {
            final showSidebar =
                widget.screenshotBytes != null && constraints.maxWidth >= 540;
            return Stack(
              children: [
                Column(
                  children: [
                    _buildTopBar(note),
                    _buildMetadataChips(note),
                    const Divider(height: 1, color: Color(0x22FFFFFF)),
                    Expanded(
                      child: Row(
                        children: [
                          Expanded(
                            child: Markdown(
                              data: note.markdownBody,
                              selectable: true,
                              padding: const EdgeInsets.all(16),
                              builders: {
                                'pre': _CodeBlockBuilder(),
                              },
                              styleSheet: MarkdownStyleSheet(
                                p: const TextStyle(
                                  color: Color(0xFFE2E8F0),
                                  fontSize: 13.5,
                                  height: 1.5,
                                ),
                                h1: const TextStyle(
                                  color: Color(0xFFF8FAFC),
                                  fontSize: 18,
                                  fontWeight: FontWeight.w700,
                                ),
                                h2: const TextStyle(
                                  color: Color(0xFF38BDF8),
                                  fontSize: 15,
                                  fontWeight: FontWeight.w600,
                                ),
                                blockquote: const TextStyle(
                                  color: Color(0xFFCBD5E1),
                                  fontSize: 12.5,
                                ),
                                blockquoteDecoration: BoxDecoration(
                                  color: const Color(0xFF1E293B),
                                  borderRadius: BorderRadius.circular(8),
                                  border: const Border(
                                    left: BorderSide(
                                      color: Color(0xFF22D3EE),
                                      width: 3,
                                    ),
                                  ),
                                ),
                                code: const TextStyle(
                                  color: Color(0xFF67E8F9),
                                  backgroundColor: Color(0xFF1E293B),
                                  fontFamily: 'Consolas',
                                  fontSize: 12.5,
                                ),
                                listBullet:
                                    const TextStyle(color: Color(0xFF22D3EE)),
                              ),
                            ),
                          ),
                          if (showSidebar)
                            Container(
                              width: 210,
                              padding: const EdgeInsets.all(12),
                              decoration: const BoxDecoration(
                                border: Border(
                                  left: BorderSide(color: Color(0x1FFFFFFF)),
                                ),
                              ),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  const Text(
                                    'Screenshot',
                                    style: TextStyle(
                                      color: Color(0xFF94A3B8),
                                      fontSize: 11,
                                      fontWeight: FontWeight.w600,
                                    ),
                                  ),
                                  const SizedBox(height: 8),
                                  Flexible(
                                    child: InkWell(
                                      onTap: () =>
                                          setState(() => _zoomScreenshot = true),
                                      borderRadius: BorderRadius.circular(10),
                                      child: ClipRRect(
                                        borderRadius: BorderRadius.circular(10),
                                        child: Image.memory(
                                          widget.screenshotBytes!,
                                          fit: BoxFit.cover,
                                        ),
                                      ),
                                    ),
                                  ),
                                  const SizedBox(height: 6),
                                  const Text(
                                    'Clique para ampliar',
                                    style: TextStyle(
                                      color: Color(0xFF64748B),
                                      fontSize: 10.5,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                        ],
                      ),
                    ),
                    const Divider(height: 1, color: Color(0x22FFFFFF)),
                    _buildFooter(note, compact: !showSidebar),
                  ],
                ),
                if (_zoomScreenshot && widget.screenshotBytes != null)
                  Positioned.fill(
                    child: GestureDetector(
                      onTap: () => setState(() => _zoomScreenshot = false),
                      child: Container(
                        decoration: BoxDecoration(
                          color: const Color(0xE6020617),
                          borderRadius: BorderRadius.circular(20),
                        ),
                        padding: const EdgeInsets.all(20),
                        child: Column(
                          children: [
                            Align(
                              alignment: Alignment.topRight,
                              child: IconButton(
                                onPressed: () =>
                                    setState(() => _zoomScreenshot = false),
                                icon: const Icon(Icons.close,
                                    color: Colors.white),
                              ),
                            ),
                            Expanded(
                              child: InteractiveViewer(
                                child: Image.memory(widget.screenshotBytes!),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
              ],
            );
          },
        ),
      ),
    );
  }

  Widget _buildTopBar(NoteViewData note) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 10, 12, 6),
      child: Row(
        children: [
          IconButton(
            onPressed: widget.onBack,
            tooltip: 'Voltar ao balão',
            icon: const Icon(Icons.arrow_back_rounded,
                size: 18, color: Color(0xFFCBD5E1)),
            visualDensity: VisualDensity.compact,
          ),
          const SizedBox(width: 4),
          Expanded(
            child: Text(
              note.title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                color: Color(0xFFF8FAFC),
                fontSize: 14.5,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
          IconButton(
            onPressed: widget.onClose,
            icon: const Icon(Icons.close, size: 18, color: Color(0xFF94A3B8)),
            visualDensity: VisualDensity.compact,
          ),
        ],
      ),
    );
  }

  Widget _buildMetadataChips(NoteViewData note) {
    final chips = <String>[
      if (note.provider.isNotEmpty) '${note.provider} · ${note.model}',
      if (note.processName.isNotEmpty && note.processName != '-')
        note.processName,
      if (note.createdAt.isNotEmpty) note.createdAt,
      ...note.tags.map((t) => '#$t'),
    ];
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
      child: Align(
        alignment: Alignment.centerLeft,
        child: Wrap(
          spacing: 6,
          runSpacing: 6,
          children: chips
              .map(
                (label) => Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                  decoration: BoxDecoration(
                    color: const Color(0xFF1E293B),
                    borderRadius: BorderRadius.circular(999),
                    border: Border.all(color: const Color(0x22FFFFFF)),
                  ),
                  child: Text(
                    label,
                    style: const TextStyle(
                      color: Color(0xFF94A3B8),
                      fontSize: 10.5,
                    ),
                  ),
                ),
              )
              .toList(),
        ),
      ),
    );
  }

  Widget _buildFooter(NoteViewData note, {bool compact = false}) {
    final hasHub = note.homeHubUrl.isNotEmpty;
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
      child: SizedBox(
        width: double.infinity,
        child: Wrap(
          spacing: 6,
          runSpacing: 6,
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Wrap(
              spacing: 4,
              runSpacing: 4,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                if (compact && widget.screenshotBytes != null)
                  TextButton.icon(
                    onPressed: () => setState(() => _zoomScreenshot = true),
                    icon: const Icon(Icons.image_outlined, size: 15),
                    label:
                        const Text('Ver print', style: TextStyle(fontSize: 12)),
                  ),
                TextButton.icon(
                  onPressed: widget.onOpenNotesDir,
                  icon: const Icon(Icons.folder_open_outlined, size: 15),
                  label: const Text('Pasta de notas',
                      style: TextStyle(fontSize: 12)),
                ),
                TextButton.icon(
                  onPressed: _copyMarkdown,
                  icon: Icon(
                    _copiedMd ? Icons.check_rounded : Icons.copy_all_rounded,
                    size: 15,
                  ),
                  label: Text(
                    _copiedMd ? 'Markdown copiado' : 'Copiar .md',
                    style: const TextStyle(fontSize: 12),
                  ),
                ),
              ],
            ),
            Tooltip(
              message: hasHub
                  ? 'Abrir nota no home-hub'
                  : 'Configure SKYFALL_HOME_HUB_URL no .env para habilitar',
              child: OutlinedButton.icon(
                onPressed: hasHub
                    ? () => widget.onOpenHomeHub(note.homeHubUrl)
                    : null,
                icon: const Icon(Icons.open_in_new_rounded, size: 14),
                label: const Text('Abrir no home-hub',
                    style: TextStyle(fontSize: 12)),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _CodeBlockBuilder extends MarkdownElementBuilder {
  @override
  bool isBlockElement() => true;

  @override
  Widget? visitElementAfterWithContext(
    BuildContext context,
    md.Element element,
    TextStyle? preferredStyle,
    TextStyle? parentStyle,
  ) {
    final code = element.textContent.trimRight();
    return _CopyableCodeBox(code: code);
  }
}

class _CopyableCodeBox extends StatefulWidget {
  const _CopyableCodeBox({required this.code});

  final String code;

  @override
  State<_CopyableCodeBox> createState() => _CopyableCodeBoxState();
}

class _CopyableCodeBoxState extends State<_CopyableCodeBox> {
  bool _copied = false;

  Future<void> _copy() async {
    await Clipboard.setData(ClipboardData(text: widget.code));
    if (!mounted) return;
    setState(() => _copied = true);
    Future.delayed(const Duration(seconds: 2), () {
      if (mounted) setState(() => _copied = false);
    });
  }

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.symmetric(vertical: 6),
      decoration: BoxDecoration(
        color: const Color(0xFF020617),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: const Color(0x26FFFFFF)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
            decoration: const BoxDecoration(
              color: Color(0xFF0F172A),
              borderRadius: BorderRadius.vertical(top: Radius.circular(10)),
            ),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                InkWell(
                  onTap: _copy,
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(
                        _copied ? Icons.check_rounded : Icons.copy_rounded,
                        size: 13,
                        color: _copied
                            ? const Color(0xFF34D399)
                            : const Color(0xFF94A3B8),
                      ),
                      const SizedBox(width: 4),
                      Text(
                        _copied ? 'Copiado' : 'Copiar código',
                        style: TextStyle(
                          color: _copied
                              ? const Color(0xFF34D399)
                              : const Color(0xFF94A3B8),
                          fontSize: 11,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.all(12),
            child: SelectableText(
              widget.code,
              style: const TextStyle(
                color: Color(0xFFE2E8F0),
                fontFamily: 'Consolas',
                fontSize: 12,
                height: 1.4,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
