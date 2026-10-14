import re

# 日本語の上限。英語などは同じ内容でも文字数が 2〜3 倍になるため、上限を分ける。
MAX_MESSAGE_CHARS = 150
MAX_MESSAGE_CHARS_NON_JAPANESE = 320
MAX_SENTENCES_WITH_PRODUCTS = 2
PRODUCT_LIST_FALLBACK = "いいの見つけたよ！下のカードで見てみてね♪"
# 日本語以外では発話の言語を判定しないので、固定の文を持てない。返答は利用者の言語に
# そろえるため、別の言語の固定文に置き換えず、言語によらない記号だけにする。
PRODUCT_LIST_FALLBACK_NON_JAPANESE = "👇"
LIST_LINE = re.compile(r"^\s*(?:\d+[\.．)、]|[-*・•])")
JAPANESE_CHARS = re.compile(r"[぀-ヿ㐀-鿿ｦ-ﾟ]")


class AgentMessagePolicy:
  """エージェント応答文を画面向けに短文化するドメインルール。"""

  def compact(self, message: str, product_count: int) -> str:
    text = message.strip()
    if not text:
      return text
    if product_count <= 0:
      return text

    japanese = self.is_japanese(text)
    if self._looks_like_product_list(text):
      if japanese:
        return PRODUCT_LIST_FALLBACK
      # 列挙の行と価格を含む行を落とし、LLM が利用者の言語で書いた前置きや質問だけ残す。
      text = self._without_list_lines(text)
      if not text:
        return PRODUCT_LIST_FALLBACK_NON_JAPANESE

    sentences = self._split_sentences(text)
    if sentences:
      text = ("" if japanese else " ").join(sentences[:MAX_SENTENCES_WITH_PRODUCTS])

    max_chars = MAX_MESSAGE_CHARS if japanese else MAX_MESSAGE_CHARS_NON_JAPANESE
    if len(text) > max_chars:
      clipped = text[:max_chars]
      last_period = max(clipped.rfind(mark) for mark in "。！？.!?")
      if last_period >= 40:
        text = clipped[: last_period + 1]
      else:
        text = clipped.rstrip() + "…"

    return text

  def fallback_for(self, utterance: str) -> str:
    """LLM が文を返さなかったときの一言。日本語以外では、別の言語を混ぜないよう発話をそのまま示す。"""
    if self.is_japanese(utterance):
      return f"「{utterance}」、探してみるね！"
    return f'"{utterance}" 🔍'

  @staticmethod
  def is_japanese(text: str) -> bool:
    return bool(JAPANESE_CHARS.search(text))

  @staticmethod
  def _without_list_lines(text: str) -> str:
    kept = [
      line.strip()
      for line in text.splitlines()
      if line.strip()
      and not LIST_LINE.match(line)
      and not re.search(r"[¥￥円★]|\d[\d,]*\s*yen", line, re.IGNORECASE)
    ]
    return " ".join(kept)

  @staticmethod
  def _split_sentences(text: str) -> list[str]:
    # 英文の「.」は小数(3.5)や略語と区別するため、後ろに空白があるときだけ文の終わりとみなす。
    parts = re.split(r"(?<=[。！？!?])\s*|(?<=\.)\s+", text.strip())
    return [part.strip() for part in parts if part and part.strip()]

  @staticmethod
  def _looks_like_product_list(message: str) -> bool:
    if message.count("円") + message.count("¥") + message.count("￥") >= 2:
      return True
    if message.count("★") >= 1 or "送料" in message:
      return True
    numbered_items = re.findall(r"(?m)^\s*\d+[\.．)、]", message)
    return len(numbered_items) >= 2
