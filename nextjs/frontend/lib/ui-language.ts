/**
 * 画面の固定文言と音声認識の言語を、利用者が話した言語に合わせる。
 *
 * 言語を選ぶ UI は置かない。最初はブラウザの言語で始め、発話が届くたびに文字種から
 * 日本語かどうかを判定して切り替える。エージェントの返答はサーバー側で発話と同じ言語にするので、
 * ここで扱うのは画面の固定文言(日本語・英語)と、Web Speech API に渡す言語タグだけ。
 * Web Speech API は話す前に言語を決める必要があり、話された言語を自動では判定できない。
 */
export type UiLanguage = 'ja' | 'en';

const JA_TEXT = {
  tagline: 'お買い物エージェント',
  voiceUnsupported: '音声入力はこのブラウザでは使えません',
  landingPlaceholder: 'キーボードで話しかける',
  send: '送信',
  listening: '聞いてるよ…',
  tapToTalkMovable: 'タップして話しかけてね（長押しで移動）',
  keyboardInput: 'キーボードで入力',
  chatPlaceholder: 'メッセージを入力...',
  closeKeyboard: 'キーボード入力を閉じる',
  checkOnAmazon: 'Amazonで確認',
  startNewConversation: '新しい会話を始める',
  newConversation: '新しい会話',
  thinking: '考え中',
  emptyChat: 'Shoppie に話しかけてね♪',
  turnLabel: (n: number) => `あなたの発言と検索結果 ${n}`,
  pendingUtterance: '送信中の発言',
  listeningUtterance: '音声入力中の発言',
  movingCharacter: 'キャラクターを移動中',
  dragToMove: '指を動かして移動',
  stopVoiceInput: '音声入力を停止',
  shoppieResponding: 'Shoppieが応答中',
  talkToShoppie: 'Shoppieに話しかける',
  talkToShoppieMovable: 'Shoppieに話しかける（長押しで移動）',
  idleHints: ['Touch me!', 'ここをタップして話してね♪', '声を出して話しかけて！', '一緒にお買い物しよう♪'],
  tapHints: ['タップして話しかけてね♪', 'ここをタップしてね♪', 'Touch me!', 'もっと探すならタップしてね♪'],
  dragReady: '移動OK！',
  listeningStatus: '聞いてるよ！',
  searchFailed: 'ごめんね、今うまく探せなかった…もう一度試してみて？',
  connectionFailed: 'ごめんね、つながらなかった…もう一度試してみて？',
  searchingFallback: (text: string) => `「${text}」、探してみるね！`,
  micBlocked: 'マイクの利用がブロックされています。SafariやChromeで開いてください',
  micUnavailable: 'マイクにアクセスできませんでした',
};

export type UiText = typeof JA_TEXT;

const EN_TEXT: UiText = {
  tagline: 'Shopping agent',
  voiceUnsupported: 'Voice input is not available in this browser',
  landingPlaceholder: 'Type to talk',
  send: 'Send',
  listening: 'Listening…',
  tapToTalkMovable: 'Tap to talk (long-press to move)',
  keyboardInput: 'Type instead',
  chatPlaceholder: 'Type a message...',
  closeKeyboard: 'Close keyboard input',
  checkOnAmazon: 'See on Amazon',
  startNewConversation: 'Start a new conversation',
  newConversation: 'New chat',
  thinking: 'Thinking',
  emptyChat: 'Talk to Shoppie♪',
  turnLabel: (n: number) => `Your message and results ${n}`,
  pendingUtterance: 'Sending message',
  listeningUtterance: 'Message being spoken',
  movingCharacter: 'Moving the character',
  dragToMove: 'Move your finger to drag',
  stopVoiceInput: 'Stop voice input',
  shoppieResponding: 'Shoppie is responding',
  talkToShoppie: 'Talk to Shoppie',
  talkToShoppieMovable: 'Talk to Shoppie (long-press to move)',
  idleHints: ['Touch me!', 'Tap here and talk to me♪', 'Say something to me!', "Let's go shopping♪"],
  tapHints: ['Tap to talk to me♪', 'Tap here♪', 'Touch me!', 'Tap to keep searching♪'],
  dragReady: 'Ready to move!',
  listeningStatus: "I'm listening!",
  searchFailed: "Sorry, I couldn't search right now… could you try again?",
  connectionFailed: "Sorry, I couldn't connect… could you try again?",
  // 英語以外(タガログ語など)の発話にも使うので、別の言語の文を混ぜず発話をそのまま示す。
  searchingFallback: (text: string) => `"${text}" 🔍`,
  micBlocked: 'Microphone access is blocked. Please open this page in Safari or Chrome',
  micUnavailable: 'Could not access the microphone',
};

const TEXTS: Record<UiLanguage, UiText> = { ja: JA_TEXT, en: EN_TEXT };

// かな・漢字が入っていれば日本語として扱う。漢字だけの発話(「財布」など)も日本語の利用者が多い。
const JAPANESE_CHARS = /[぀-ヿ㐀-鿿ｦ-ﾟ]/;
// 数字・記号・絵文字だけの発話では言語が分からないので、いまの言語を保つ。
const LETTERS = /\p{L}/u;

export function detectUtteranceLanguage(text: string): UiLanguage | null {
  if (JAPANESE_CHARS.test(text)) return 'ja';
  if (LETTERS.test(text)) return 'en';
  return null;
}

function browserLanguages(): readonly string[] {
  if (typeof navigator === 'undefined') return [];
  return navigator.languages?.length ? navigator.languages : [navigator.language];
}

function initialLanguage(): UiLanguage {
  const first = browserLanguages()[0];
  return !first || first.toLowerCase().startsWith('ja') ? 'ja' : 'en';
}

let current: UiLanguage | null = null;
const listeners = new Set<() => void>();

function applyLanguage(language: UiLanguage) {
  current = language;
  if (typeof document !== 'undefined') document.documentElement.lang = language;
}

export function getUiLanguage(): UiLanguage {
  if (current === null) {
    // サーバーで描画するときはブラウザが無いので、状態を持たずに日本語を返す。
    if (typeof navigator === 'undefined') return 'ja';
    applyLanguage(initialLanguage());
  }
  return current as UiLanguage;
}

export function uiTextFor(language: UiLanguage): UiText {
  return TEXTS[language];
}

export function getUiText(): UiText {
  return TEXTS[getUiLanguage()];
}

/** 発話の言語に画面を合わせる。判定できない発話では何もしない。 */
export function followUtteranceLanguage(text: string) {
  const next = detectUtteranceLanguage(text);
  if (!next || next === getUiLanguage()) return;
  applyLanguage(next);
  listeners.forEach((listener) => listener());
}

/**
 * Web Speech API に渡す言語タグ。日本語でなければ、ブラウザの言語のうち日本語以外の
 * 最初のもの(例: fil-PH)を使い、無ければ英語にする。
 */
export function speechRecognitionLang(): string {
  if (getUiLanguage() === 'ja') return 'ja-JP';
  return browserLanguages().find((tag) => !tag.toLowerCase().startsWith('ja')) ?? 'en-US';
}

export function subscribeUiLanguage(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
