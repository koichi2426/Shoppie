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
  micBlockedInApp: 'このアプリ内ではマイクが使えません。SafariやChromeで開いてください',
  micBlocked: 'マイクが許可されていません。ブラウザの設定で、このサイトのマイクを許可してね',
  speechServiceUnavailable: '音声入力を始められませんでした。端末の設定で音声入力がオンになっているか確認してね',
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
  micBlockedInApp: "The microphone can't be used inside this app. Please open this page in Safari or Chrome",
  micBlocked: 'Microphone access is not allowed. Please allow the microphone for this site in your browser settings',
  speechServiceUnavailable: "Couldn't start voice input. Please check that dictation is turned on in your device settings",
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

// Safari の音声認識は、言語と地域の組み合わせが対応表に無いと service-not-allowed を返す
// (例: iPhone の言語が英語・地域が日本だと en-JP になる)。英語は対応の多い地域だけ残し、ほかは en-US にする。
const ENGLISH_REGIONS = new Set(['US', 'GB', 'AU', 'CA', 'IN', 'IE', 'NZ', 'SG', 'ZA']);

function normalizeSpeechTag(tag: string): string {
  const [language, region] = tag.split('-');
  if (language.toLowerCase() !== 'en') return tag;
  return region && ENGLISH_REGIONS.has(region.toUpperCase()) ? `en-${region.toUpperCase()}` : 'en-US';
}

/**
 * Web Speech API に渡す言語タグの候補を、使いたい順に返す。日本語なら ja-JP。
 * そうでなければブラウザの言語のうち日本語以外のもの、en-US、最後に ja-JP。
 * 先頭の言語が端末で使えなかったときに、次の候補で始め直すために使う。
 */
export function speechRecognitionLangs(): string[] {
  if (getUiLanguage() === 'ja') return ['ja-JP'];
  const preferred = browserLanguages()
    .filter((tag) => !tag.toLowerCase().startsWith('ja'))
    .map(normalizeSpeechTag);
  return [...new Set([...preferred, 'en-US', 'ja-JP'])];
}

/** Instagram・Facebook・LINE のアプリ内ブラウザ。マイクが使えないことが多い。 */
export function isInAppBrowser(): boolean {
  if (typeof navigator === 'undefined') return false;
  return /Instagram|FBAN|FBAV|Line\//i.test(navigator.userAgent);
}

export function subscribeUiLanguage(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
