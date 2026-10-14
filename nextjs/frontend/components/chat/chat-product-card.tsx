'use client';

import { useState } from 'react';
import Image from 'next/image';
import type { Product } from '@/types/api';
import { useUiText } from '@/hooks/use-ui-text';

type DisplayProduct = Product & { marketplace?: string | null };

const MARKETPLACE_STYLES: Record<string, string> = {
  Yahoo: 'bg-red-500/20 text-red-200 border-red-400/30',
  楽天: 'bg-pink-500/20 text-pink-200 border-pink-400/30',
  Amazon: 'bg-amber-500/20 text-amber-200 border-amber-400/30',
};

function ProductImage({ src, alt }: { src: string; alt: string }) {
  const [failed, setFailed] = useState(false);

  if (!src || failed) {
    return (
      <div
        className="absolute inset-0 flex items-center justify-center bg-gradient-to-br from-white/10 to-white/5 text-white/30"
        aria-hidden="true"
      >
        <svg
          viewBox="0 0 24 24"
          className="w-8 h-8 sm:w-10 sm:h-10 opacity-50"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
        >
          <rect x="3" y="3" width="18" height="18" rx="2" />
          <circle cx="8.5" cy="8.5" r="1.5" fill="currentColor" stroke="none" />
          <path d="M21 15l-5-5L5 21" />
        </svg>
      </div>
    );
  }

  return (
    <Image
      src={encodeURI(src)}
      alt={alt}
      fill
      className="object-cover"
      sizes="(max-width: 640px) 33vw, 20vw"
      onError={() => setFailed(true)}
    />
  );
}

export function ChatProductCard({
  product,
  onOpen,
}: {
  product: DisplayProduct;
  onOpen?: () => void;
}) {
  const t = useUiText();
  const marketplace = product.marketplace ?? null;
  const badgeClass =
    marketplace && MARKETPLACE_STYLES[marketplace]
      ? MARKETPLACE_STYLES[marketplace]
      : 'bg-white/10 text-white/70 border-white/15';
  const imageUrl = product.image_urls[0]?.trim() ?? '';

  return (
    <a
      href={product.affiliate_url}
      target="_blank"
      rel="noopener noreferrer"
      onClick={onOpen}
      // 中クリックで新しいタブに開いた場合も、商品を開いたとして数える
      onAuxClick={(event) => {
        if (event.button === 1) onOpen?.();
      }}
      className="block h-full rounded-lg border border-white/10 bg-white/5 hover:bg-white/10 hover:border-cyan-400/30 transition-all overflow-hidden"
    >
      <div className="relative aspect-square w-full bg-white/5">
        <ProductImage src={imageUrl} alt={product.title} />
        {marketplace && (
          <span
            className={`absolute top-1 left-1 rounded-full border px-1.5 py-px text-[9px] font-semibold backdrop-blur-sm ${badgeClass}`}
          >
            {marketplace}
          </span>
        )}
      </div>
      <div className="p-1.5 sm:p-2">
        <p className="text-[10px] sm:text-xs font-medium text-white line-clamp-2 leading-snug mb-0.5 min-h-[2rem] sm:min-h-[2.25rem]">
          {product.title}
        </p>
        <p className="text-xs sm:text-sm font-bold text-cyan-300">
          {product.price > 0
            ? `¥${product.price.toLocaleString()}`
            : t.checkOnAmazon}
        </p>
      </div>
    </a>
  );
}

export function ProductGrid({
  products,
  onProductOpen,
}: {
  products: DisplayProduct[];
  // rank は返答の中での表示順(1 始まり)
  onProductOpen?: (product: DisplayProduct, rank: number) => void;
}) {
  if (products.length === 0) {
    return null;
  }

  return (
    <div className="grid grid-cols-3 gap-2 sm:gap-3">
      {products.map((product, index) => (
        <ChatProductCard
          key={`${product.affiliate_url}-${index}`}
          product={product}
          onOpen={onProductOpen ? () => onProductOpen(product, index + 1) : undefined}
        />
      ))}
    </div>
  );
}
