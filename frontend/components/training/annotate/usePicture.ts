import { useEffect, useState } from "react";

/** The picture at an address once it has come; until then the one before it. */
export function usePicture(url: string) {
  const [shown, setShown] = useState<{ url: string; picture: HTMLImageElement | null }>({ url: "", picture: null });
  useEffect(() => {
    const picture = new Image();
    picture.onload = () => setShown({ url, picture });
    picture.onerror = () => setShown({ url, picture: null });
    picture.src = url;
    return () => {
      picture.onload = picture.onerror = null;
    };
  }, [url]);
  return { picture: shown.picture, loading: shown.url !== url, failed: shown.url === url && !shown.picture };
}

/** Fetches pictures that are likely to be opened next. */
export function usePreload(urls: string[]) {
  const all = urls.join("\n");
  useEffect(() => {
    for (const url of all.split("\n").filter(Boolean)) new Image().src = url;
  }, [all]);
}
