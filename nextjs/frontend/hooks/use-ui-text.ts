import { useSyncExternalStore } from 'react';
import { getUiLanguage, subscribeUiLanguage, uiTextFor, type UiLanguage, type UiText } from '@/lib/ui-language';

// サーバーの描画は layout の lang="ja" に合わせて日本語にし、水和の後にブラウザ・発話の言語へ切り替える。
const serverLanguage = (): UiLanguage => 'ja';

export function useUiText(): UiText {
  return uiTextFor(useSyncExternalStore(subscribeUiLanguage, getUiLanguage, serverLanguage));
}
