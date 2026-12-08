import { continueRender, delayRender } from "remotion";
import antonRegularUrl from "./assets/fonts/Anton-Regular.ttf";
import instrumentSerifItalicUrl from "./assets/fonts/InstrumentSerif-Italic.woff2";
import instrumentSerifRegularUrl from "./assets/fonts/InstrumentSerif-Regular.woff2";
import interVariableUrl from "./assets/fonts/Inter-Variable-latin.woff2";
import jetBrainsMonoUrl from "./assets/fonts/JetBrainsMono-latin.woff2";
import manropeUrl from "./assets/fonts/Manrope-latin.woff2";
import montserratExtraBoldUrl from "./assets/fonts/Montserrat-ExtraBold.ttf";
import plusJakartaExtraBoldUrl from "./assets/fonts/PlusJakartaSans-ExtraBold.ttf";
import poppinsBlackUrl from "./assets/fonts/Poppins-Black.ttf";

let fontsLoaded = false;

export function ensureFontsLoaded(): void {
  if (fontsLoaded || typeof window === "undefined" || typeof FontFace === "undefined") {
    return;
  }
  fontsLoaded = true;
  const handle = delayRender("Loading bundled SpectreMotion fonts");
  const specs: Array<{ family: string; url: string; weight: string; style?: "normal" | "italic" }> = [
    { family: "Anton", url: antonRegularUrl, weight: "400" },
    { family: "Poppins", url: poppinsBlackUrl, weight: "100 900" },
    { family: "Inter", url: interVariableUrl, weight: "300 900", style: "normal" },
    { family: "Instrument Serif", url: instrumentSerifRegularUrl, weight: "400", style: "normal" },
    { family: "Instrument Serif", url: instrumentSerifItalicUrl, weight: "400", style: "italic" },
    { family: "Plus Jakarta Sans", url: plusJakartaExtraBoldUrl, weight: "100 900" },
    { family: "Montserrat", url: montserratExtraBoldUrl, weight: "100 900" },
    { family: "JetBrains Mono", url: jetBrainsMonoUrl, weight: "100 900" },
    { family: "Manrope", url: manropeUrl, weight: "100 900" },
  ];

  const timeout = window.setTimeout(() => {
    continueRender(handle);
  }, 4000);

  Promise.allSettled(
    specs.map(async (s) => {
      const face = new FontFace(s.family, `url(${s.url})`, {
        weight: s.weight,
        style: s.style ?? "normal",
      });
      const loaded = await face.load();
      document.fonts.add(loaded);
    })
  ).finally(() => {
    window.clearTimeout(timeout);
    continueRender(handle);
  });
}
