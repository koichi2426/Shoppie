import { useEffect, useMemo, useState } from 'react';
import { useUiText } from '@/hooks/use-ui-text';

const HINT_ROTATE_MS = 5000;

interface UseCharacterHintsOptions {
  isListening: boolean;
  loading: boolean;
  isDragging?: boolean;
  isDragReady?: boolean;
  enabled?: boolean;
  hasPersistentMessage?: boolean;
}

export function useCharacterHints({
  isListening,
  loading,
  isDragging = false,
  isDragReady = false,
  enabled = true,
  hasPersistentMessage = false,
}: UseCharacterHintsOptions) {
  const [hintIndex, setHintIndex] = useState(0);

  const t = useUiText();
  const hints = hasPersistentMessage ? t.tapHints : t.idleHints;

  const statusText = useMemo(() => {
    if (isDragging) return null;
    if (isDragReady) return t.dragReady;
    if (loading) return null;
    if (isListening) return t.listeningStatus;
    return null;
  }, [isDragging, isDragReady, loading, isListening, t]);

  const isIdle = enabled && !statusText;

  useEffect(() => {
    if (!isIdle) return;

    const timer = window.setInterval(() => {
      setHintIndex((current) => (current + 1) % hints.length);
    }, HINT_ROTATE_MS);

    return () => window.clearInterval(timer);
  }, [isIdle, hints.length]);

  const text = statusText ?? (isIdle ? hints[hintIndex] : null);
  const showBubble = Boolean(text);

  return {
    text: text ?? '',
    showBubble,
    isHint: isIdle,
  };
}
