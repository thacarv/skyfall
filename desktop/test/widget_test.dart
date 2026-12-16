import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:skyfall_desktop/models/hud_models.dart';
import 'package:skyfall_desktop/widgets/note_reader_card.dart';
import 'package:skyfall_desktop/widgets/orb_widget.dart';
import 'package:skyfall_desktop/widgets/speech_bubble.dart';

final Uint8List _samplePng = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a6f0AAAAASUVORK5CYII=',
);

void main() {
  test('HudTurnResult.fromJson tolerates invalid base64 and missing optional fields', () {
    final res = HudTurnResult.fromJson({
      'answer': 'Tudo certo.',
      'screenshot_base64': 'not-valid-base64!!!',
      'can_save_note': false,
    });
    expect(res.answer, 'Tudo certo.');
    expect(res.screenshotBytes, isNull);
    expect(res.pendingActions, isEmpty);
  });

  testWidgets('SpeechBubble displays answer and locks buttons while approving',
      (WidgetTester tester) async {
    String? approvedId;
    final result = HudTurnResult(
      provider: 'ollama',
      model: 'qwen3-vl:2b',
      escalatedFromLocal: false,
      transcribedPrompt: 'Abra a pasta',
      answer: 'Encontrei a pasta de notas.',
      activeWindow: 'Terminal',
      processName: 'WindowsTerminal.exe',
      screenshotBytes: null,
      note: null,
      canSaveNote: true,
      pendingActions: [
        PendingActionItem(
          id: 'act1',
          type: 'open_path',
          params: {'path': './notes'},
          reason: 'Abrir notas',
        ),
      ],
      actionResults: const [],
    );

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SpeechBubble(
            state: HudState.ready,
            activeWindow: 'Terminal',
            processName: 'WindowsTerminal.exe',
            result: result,
            errorMessage: '',
            onClose: () {},
            onSubmitText: (_, _) {},
            onStartVoice: () {},
            onApproveAction: (id) => approvedId = id,
            onRejectAction: (_) {},
            onSaveNote: () {},
            onExpandNote: () {},
          ),
        ),
      ),
    );

    expect(find.text('Encontrei a pasta de notas.'), findsOneWidget);
    expect(find.text('Aprovar'), findsOneWidget);
    expect(find.text('Salvar nota'), findsOneWidget);

    await tester.tap(find.text('Aprovar'));
    await tester.pump();
    expect(approvedId, 'act1');
    expect(find.text('Executando...'), findsOneWidget);
  });

  testWidgets('NoteReaderCard renders metadata chips, screenshot zoom, and fits compact viewports',
      (WidgetTester tester) async {
    final note = NoteViewData(
      title: 'Erro no Build',
      markdownBody: '# Erro no Build\n\n```python\nprint("ok")\n```',
      notePath: 'notes/erro.md',
      screenshotPath: 'assets/erro.jpg',
      homeHubUrl: 'http://192.168.0.62:3000/notes?file=erro.md',
      provider: 'gemini',
      model: 'gemini-2.5-flash',
      activeWindow: 'VS Code',
      processName: 'Code.exe',
      createdAt: '2026-12-15T16:00:00-03:00',
      tags: ['bug'],
    );

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SizedBox(
            width: 480,
            height: 400,
            child: NoteReaderCard(
              note: note,
              screenshotBytes: _samplePng,
              onBack: () {},
              onClose: () {},
              onOpenNotesDir: () {},
              onOpenHomeHub: (_) {},
            ),
          ),
        ),
      ),
    );

    expect(find.text('Erro no Build'), findsWidgets);
    expect(find.text('gemini · gemini-2.5-flash'), findsOneWidget);
    expect(find.text('Ver print'), findsOneWidget);
    expect(find.text('Abrir no home-hub'), findsOneWidget);

    await tester.tap(find.text('Ver print'));
    await tester.pump();
    expect(find.byType(InteractiveViewer), findsOneWidget);
  });

  testWidgets('SkyfallOrb renders and handles secondary tap',
      (WidgetTester tester) async {
    var closed = false;
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SkyfallOrb(
            state: HudState.listening,
            audioLevel: 0.6,
            onSecondaryTap: () => closed = true,
          ),
        ),
      ),
    );

    expect(find.byType(SkyfallOrb), findsOneWidget);
    await tester.tap(find.byType(SkyfallOrb), buttons: kSecondaryMouseButton);
    await tester.pump();
    expect(closed, isTrue);
  });

  testWidgets('SpeechBubble shows live thinking and collapsible Ver raciocinio chip',
      (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SpeechBubble(
            state: HudState.analyzing,
            activeWindow: 'VS Code',
            processName: 'Code.exe',
            result: null,
            errorMessage: '',
            liveTranscript: 'O que é esse erro?',
            streamingThinking: 'Checking the terminal line...',
            streamingText: '',
            onClose: () {},
            onSubmitText: (_, _) {},
            onStartVoice: () {},
            onApproveAction: (_) {},
            onRejectAction: (_) {},
            onSaveNote: () {},
            onExpandNote: () {},
          ),
        ),
      ),
    );

    expect(find.text('Pensando...'), findsOneWidget);
    expect(find.text('Checking the terminal line...'), findsOneWidget);

    // As soon as final answer chunks start arriving during analyzing, thinking auto-collapses
    // and header shows activeProvider/activeModel instead of any stale previous result.
    final staleCloudResult = HudTurnResult(
      provider: 'gemini',
      model: 'gemini-2.5-flash',
      escalatedFromLocal: false,
      transcribedPrompt: null,
      answer: 'Old cloud answer',
      activeWindow: 'Chrome',
      processName: 'chrome.exe',
      screenshotBytes: null,
      note: null,
      canSaveNote: false,
      pendingActions: const [],
      actionResults: const [],
    );

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SpeechBubble(
            state: HudState.analyzing,
            activeWindow: 'VS Code',
            processName: 'Code.exe',
            activeProvider: 'ollama',
            activeModel: 'qwen3-vl:4b',
            result: staleCloudResult,
            errorMessage: '',
            liveTranscript: 'O que é esse erro?',
            streamingThinking: 'Checking the terminal line...',
            streamingText: 'Faltou instalar **httpx**.',
            onClose: () {},
            onSubmitText: (_, _) {},
            onStartVoice: () {},
            onApproveAction: (_) {},
            onRejectAction: (_) {},
            onSaveNote: () {},
            onExpandNote: () {},
          ),
        ),
      ),
    );

    expect(find.text('LOCAL · qwen3-vl:4b'), findsOneWidget);
    expect(find.text('Ver raciocínio'), findsOneWidget);
    expect(find.text('Checking the terminal line...'), findsNothing);

    final readyResult = HudTurnResult(
      provider: 'ollama',
      model: 'qwen3-vl:4b',
      escalatedFromLocal: false,
      transcribedPrompt: null,
      answer: 'Faltou instalar **httpx**.',
      thinkingText: 'Checking the terminal line...',
      activeWindow: 'VS Code',
      processName: 'Code.exe',
      screenshotBytes: null,
      note: null,
      canSaveNote: false,
      pendingActions: const [],
      actionResults: const [],
    );

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SpeechBubble(
            state: HudState.ready,
            activeWindow: 'VS Code',
            processName: 'Code.exe',
            result: readyResult,
            errorMessage: '',
            onClose: () {},
            onSubmitText: (_, _) {},
            onStartVoice: () {},
            onApproveAction: (_) {},
            onRejectAction: (_) {},
            onSaveNote: () {},
            onExpandNote: () {},
          ),
        ),
      ),
    );

    expect(find.text('Ver raciocínio'), findsOneWidget);
    await tester.tap(find.text('Ver raciocínio'));
    await tester.pump();
    expect(find.text('Ocultar raciocínio'), findsOneWidget);
    expect(find.text('Checking the terminal line...'), findsOneWidget);
  });

  testWidgets(
      'SpeechBubble pauses auto-scroll when user scrolls up during streaming and resumes at bottom',
      (WidgetTester tester) async {
    Widget buildStreaming(String text) {
      return MaterialApp(
        home: Scaffold(
          body: SpeechBubble(
            state: HudState.analyzing,
            activeWindow: 'VS Code',
            processName: 'Code.exe',
            result: null,
            errorMessage: '',
            streamingText: text,
            onClose: () {},
            onSubmitText: (_, _) {},
            onStartVoice: () {},
            onApproveAction: (_) {},
            onRejectAction: (_) {},
            onSaveNote: () {},
            onExpandNote: () {},
          ),
        ),
      );
    }

    final initialLines =
        List.generate(25, (i) => 'Linha $i com conteúdo para rolar bastante.').join('\n\n');
    await tester.pumpWidget(buildStreaming(initialLines));
    await tester.pump();

    final scrollableFinder = find.byType(Scrollable).first;
    final scrollableState = tester.state<ScrollableState>(scrollableFinder);
    final controller = scrollableState.position;

    // Appending a chunk while at bottom keeps auto-following to maxScrollExtent.
    await tester.pumpWidget(
      buildStreaming('$initialLines\n\nNova linha 25 que força scroll.'),
    );
    await tester.pump();
    expect(controller.pixels, equals(controller.maxScrollExtent));
    expect(controller.maxScrollExtent, greaterThan(100));

    // User drags/scrolls up; subsequent chunks must NOT yank scroll back to bottom.
    await tester.drag(scrollableFinder, const Offset(0, 180));
    await tester.pump();
    final userOffset = controller.pixels;
    expect(userOffset, lessThan(controller.maxScrollExtent - 20));

    await tester.pumpWidget(
      buildStreaming('$initialLines\n\nNova linha 25 que força scroll.\n\nLinha 26 chegando.'),
    );
    await tester.pump();
    expect(controller.pixels, closeTo(userOffset, 1.0));

    // User scrolls back down to the bottom; sticky auto-scroll resumes.
    await tester.drag(scrollableFinder, const Offset(0, -600));
    await tester.pump();
    expect(controller.pixels, closeTo(controller.maxScrollExtent, 1.0));

    await tester.pumpWidget(
      buildStreaming(
        '$initialLines\n\nNova linha 25 que força scroll.\n\nLinha 26 chegando.\n\nLinha 27 final.',
      ),
    );
    await tester.pump();
    expect(controller.pixels, equals(controller.maxScrollExtent));
  });
}
