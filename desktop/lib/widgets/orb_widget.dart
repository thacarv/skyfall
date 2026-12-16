import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:skyfall_desktop/models/hud_models.dart';

class SkyfallOrb extends StatefulWidget {
  const SkyfallOrb({
    super.key,
    required this.state,
    required this.audioLevel,
    this.onTap,
    this.onSecondaryTap,
  });

  final HudState state;
  final double audioLevel;
  final VoidCallback? onTap;
  final VoidCallback? onSecondaryTap;

  @override
  State<SkyfallOrb> createState() => _SkyfallOrbState();
}

class _SkyfallOrbState extends State<SkyfallOrb>
    with SingleTickerProviderStateMixin {
  late final AnimationController _spinController;

  @override
  void initState() {
    super.initState();
    _spinController = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1800),
    )..repeat();
  }

  @override
  void dispose() {
    _spinController.dispose();
    super.dispose();
  }

  Color _accentColor() {
    switch (widget.state) {
      case HudState.listening:
        return const Color(0xFF00E5FF);
      case HudState.analyzing:
        return const Color(0xFF38BDF8);
      case HudState.privacyBlocked:
        return const Color(0xFFF59E0B);
      case HudState.error:
        return const Color(0xFFEF4444);
      case HudState.ready:
      case HudState.textInput:
      case HudState.idle:
        return const Color(0xFF22D3EE);
    }
  }

  @override
  Widget build(BuildContext context) {
    final accent = _accentColor();
    final level = widget.state == HudState.listening
        ? widget.audioLevel.clamp(0.0, 1.0)
        : 0.0;
    final scale = 1.0 + level * 0.16;

    return GestureDetector(
      onTap: widget.onTap,
      onSecondaryTap: widget.onSecondaryTap,
      child: Tooltip(
        message: 'Botão direito para fechar',
        waitDuration: const Duration(milliseconds: 700),
        child: MouseRegion(
          cursor: SystemMouseCursors.click,
          child: SizedBox(
            width: 96,
            height: 96,
            child: AnimatedScale(
              scale: scale,
              duration: const Duration(milliseconds: 70),
              curve: Curves.easeOut,
              child: AnimatedBuilder(
                animation: _spinController,
                builder: (context, _) {
                  return CustomPaint(
                    painter: _OrbPainter(
                      state: widget.state,
                      accent: accent,
                      audioLevel: level,
                      progress: _spinController.value,
                    ),
                  );
                },
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _OrbPainter extends CustomPainter {
  _OrbPainter({
    required this.state,
    required this.accent,
    required this.audioLevel,
    required this.progress,
  });

  final HudState state;
  final Color accent;
  final double audioLevel;
  final double progress;

  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    final baseRadius = size.width * 0.31;

    // Outer ambient glow
    final glowRadius = baseRadius * (1.28 + audioLevel * 0.35);
    final glowPaint = Paint()
      ..shader = RadialGradient(
        colors: [
          accent.withValues(alpha: 0.42 + audioLevel * 0.25),
          accent.withValues(alpha: 0.0),
        ],
      ).createShader(Rect.fromCircle(center: center, radius: glowRadius));
    canvas.drawCircle(center, glowRadius, glowPaint);

    // Core dark glass sphere (aligned with MacBot dark circular screen)
    final corePaint = Paint()
      ..shader = RadialGradient(
        center: const Alignment(-0.3, -0.3),
        colors: [
          const Color(0xFF1E293B),
          const Color(0xFF090E1A),
        ],
      ).createShader(Rect.fromCircle(center: center, radius: baseRadius));
    canvas.drawCircle(center, baseRadius, corePaint);

    // Rim stroke
    final rimPaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = state == HudState.listening ? 2.4 + audioLevel * 1.4 : 2.0
      ..color = accent.withValues(alpha: 0.85);
    canvas.drawCircle(center, baseRadius, rimPaint);

    if (state == HudState.analyzing) {
      // Rotating luminous arc while processing
      final arcPaint = Paint()
        ..style = PaintingStyle.stroke
        ..strokeCap = StrokeCap.round
        ..strokeWidth = 3.2
        ..color = Colors.white.withValues(alpha: 0.9);
      final startAngle = progress * math.pi * 2;
      canvas.drawArc(
        Rect.fromCircle(center: center, radius: baseRadius + 5),
        startAngle,
        math.pi * 0.65,
        false,
        arcPaint,
      );
    }

    // Minimalist MacBot-inspired twin glowing eyes / indicator inside the orb
    final eyePaint = Paint()
      ..color = accent
      ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 1.5);

    if (state == HudState.privacyBlocked || state == HudState.error) {
      final barRect = RRect.fromRectAndRadius(
        Rect.fromCenter(center: center.translate(0, -3), width: 4, height: 13),
        const Radius.circular(2),
      );
      canvas.drawRRect(barRect, eyePaint);
      canvas.drawCircle(center.translate(0, 8), 2.3, eyePaint);
    } else {
      final bob = state == HudState.analyzing
          ? math.sin(progress * math.pi * 2) * 2.0
          : 0.0;
      final eyeHeight = state == HudState.listening
          ? 9.0 + audioLevel * 5.0
          : 8.0;
      final leftEye = RRect.fromRectAndRadius(
        Rect.fromCenter(
          center: center.translate(-7, bob),
          width: 5.0,
          height: eyeHeight,
        ),
        const Radius.circular(3),
      );
      final rightEye = RRect.fromRectAndRadius(
        Rect.fromCenter(
          center: center.translate(7, bob),
          width: 5.0,
          height: eyeHeight,
        ),
        const Radius.circular(3),
      );
      canvas.drawRRect(leftEye, eyePaint);
      canvas.drawRRect(rightEye, eyePaint);
    }
  }

  @override
  bool shouldRepaint(covariant _OrbPainter oldDelegate) {
    return oldDelegate.state != state ||
        oldDelegate.audioLevel != audioLevel ||
        oldDelegate.progress != progress ||
        oldDelegate.accent != accent;
  }
}
