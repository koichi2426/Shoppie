import { useEffect, useRef, useState } from 'react';
import { clientLogger } from '@/lib/client-logger';
import { getUiText, isInAppBrowser, speechRecognitionLangs } from '@/lib/ui-language';
import type {
  SpeechRecognitionErrorEvent,
  SpeechRecognitionEvent,
  SpeechRecognitionInstance,
  WindowWithSpeechRecognition,
} from '@/types/speech-recognition';

interface UseSpeechRecognitionOptions {
  onFinalTranscript: (text: string) => void;
  loadingRef: React.RefObject<boolean>;
  disabled?: boolean;
}

export function useSpeechRecognition({
  onFinalTranscript,
  loadingRef,
  disabled = false,
}: UseSpeechRecognitionOptions) {
  const [isListening, setIsListening] = useState(false);
  const [transcript, setTranscript] = useState('');
  const [isSupported, setIsSupported] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const recognitionRef = useRef<SpeechRecognitionInstance | null>(null);
  const silenceTimerRef = useRef<NodeJS.Timeout | null>(null);
  const lastVoiceInputRef = useRef('');
  const onFinalTranscriptRef = useRef(onFinalTranscript);
  // 端末で使えなかった言語。ページを開いているあいだは次の候補を使う。
  const failedLangsRef = useRef(new Set<string>());
  // 言語が使えずに止まったとき、onend で次の候補の言語で始め直す。
  const retryWithNextLangRef = useRef(false);

  onFinalTranscriptRef.current = onFinalTranscript;

  const nextLang = () =>
    speechRecognitionLangs().find((tag) => !failedLangsRef.current.has(tag)) ?? 'ja-JP';

  const stopRecognition = () => {
    if (!recognitionRef.current) return;
    try {
      recognitionRef.current.stop();
    } catch {
      // already stopped
    }
    setIsListening(false);
  };

  const startRecognition = () => {
    if (!recognitionRef.current || loadingRef.current || disabled) return;
    setMicError(null);
    // 認識の言語は話し始める前に決める必要があるので、直前の発話の言語に合わせてから開始する。
    recognitionRef.current.lang = nextLang();
    try {
      recognitionRef.current.start();
      setIsListening(true);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      if (/already started|recognition has already started/i.test(message)) {
        setIsListening(true);
        setMicError(null);
        return;
      }
      clientLogger.warn('voice recognition start threw', { error: message });
      // onstart / onerror が来るまで断定しない（WebKitでは throw 後も動くことがある）
    }
  };

  useEffect(() => {
    if (disabled) {
      stopRecognition();
      setTranscript('');
    }
  }, [disabled]);

  useEffect(() => {
    if (typeof window === 'undefined') return;

    const win = window as WindowWithSpeechRecognition;
    const SpeechRecognitionCtor = win.SpeechRecognition || win.webkitSpeechRecognition;

    if (!SpeechRecognitionCtor) return;

    setIsSupported(true);
    const recognition = new SpeechRecognitionCtor();
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.lang = nextLang();

    recognition.onstart = () => {
      setIsListening(true);
      setMicError(null);
    };

    recognition.onresult = (event: SpeechRecognitionEvent) => {
      if (loadingRef.current) return;

      setMicError(null);

      let interimTranscript = '';
      let finalTranscript = '';

      for (let i = event.resultIndex; i < event.results.length; i++) {
        const text = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          finalTranscript += text;
        } else {
          interimTranscript += text;
        }
      }

      setTranscript(finalTranscript || interimTranscript);

      if (finalTranscript.trim() && finalTranscript !== lastVoiceInputRef.current) {
        lastVoiceInputRef.current = finalTranscript;
        onFinalTranscriptRef.current(finalTranscript);

        if (silenceTimerRef.current) {
          clearTimeout(silenceTimerRef.current);
        }
        silenceTimerRef.current = setTimeout(() => {
          setTranscript('');
        }, 2000);
      }
    };

    recognition.onerror = (event: SpeechRecognitionErrorEvent) => {
      const code = event.error;
      if (code === 'aborted' || code === 'no-speech') {
        return;
      }

      clientLogger.warn('voice recognition error', { error: code, lang: recognition.lang });
      setIsListening(false);

      if (code === 'service-not-allowed' || code === 'language-not-supported') {
        // Safari は端末で使えない言語(en-JP など)を service-not-allowed で返す。
        // 使える言語が残っていれば、案内を出さずに次の言語で始め直す。
        failedLangsRef.current.add(recognition.lang);
        if (speechRecognitionLangs().some((tag) => !failedLangsRef.current.has(tag))) {
          retryWithNextLangRef.current = true;
          return;
        }
        setMicError(getUiText().speechServiceUnavailable);
      } else if (code === 'not-allowed') {
        setMicError(isInAppBrowser() ? getUiText().micBlockedInApp : getUiText().micBlocked);
      } else if (code === 'audio-capture') {
        setMicError(getUiText().micUnavailable);
      }
    };

    recognition.onend = () => {
      setIsListening(false);
      if (!retryWithNextLangRef.current) return;
      retryWithNextLangRef.current = false;
      recognition.lang = nextLang();
      try {
        recognition.start();
        setIsListening(true);
      } catch (error) {
        clientLogger.warn('voice recognition retry threw', {
          error: error instanceof Error ? error.message : String(error),
          lang: recognition.lang,
        });
      }
    };

    recognitionRef.current = recognition;

    return () => {
      if (silenceTimerRef.current) {
        clearTimeout(silenceTimerRef.current);
      }
      recognition.stop();
    };
  }, [loadingRef]);

  const toggleRecognition = () => {
    if (disabled) return;
    if (isListening) {
      stopRecognition();
      setTranscript('');
      setMicError(null);
    } else {
      setTranscript('');
      startRecognition();
    }
  };

  const clearTranscript = () => setTranscript('');

  return {
    isListening,
    transcript,
    isSupported,
    micError,
    toggleRecognition,
    stopRecognition,
    clearTranscript,
  };
}
