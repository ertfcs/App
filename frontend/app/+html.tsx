// @ts-nocheck
import { ScrollViewStyleReset } from "expo-router/html";
import type { PropsWithChildren } from "react";

// Pages are drawn for a phone, a tablet and a computer screen (scripts/build-web.sh) and the server
// sends each screen its own (backend/site_hosting.py). If the screen turns out to be of another
// size class (a first visit, guessed wrong), the page stays hidden until the app has laid it out
// for that screen. The page notes the real size class in a cookie, so the next pages are right.
const SCREEN = ["tablet", "desktop"].includes(process.env.STATIC_SCREEN) ? process.env.STATIC_SCREEN : "phone";
const OTHER_SIZES = {
  phone: "(min-width: 768px)",
  tablet: "(max-width: 767px), (min-width: 1100px)",
  desktop: "(max-width: 1099px)",
}[SCREEN];
const HIDE_UNTIL_READY = `@media ${OTHER_SIZES} { html:not(.app-ready) #root { visibility: hidden; } }`;
const NOTE_SCREEN = `try{var w=innerWidth;document.cookie="scr="+(w<768?"phone":w<1100?"tablet":"desktop")+";path=/;max-age=31536000;samesite=lax"}catch(e){}`;

export default function Root({ children }: PropsWithChildren) {
  return (
    <html lang="en" data-screen={SCREEN} style={{ height: "100%" }}>
      <head>
        <meta charSet="utf-8" />
        <meta httpEquiv="X-UA-Compatible" content="IE=edge" />
        <meta
          name="viewport"
          content="width=device-width, initial-scale=1, shrink-to-fit=no"
        />
        {/*
          Disable body scrolling on web to make ScrollView components work correctly.
          If you want to enable scrolling, remove `ScrollViewStyleReset` and
          set `overflow: auto` on the body style below.
        */}
        <script dangerouslySetInnerHTML={{ __html: NOTE_SCREEN }} />
        <ScrollViewStyleReset />
        <style
          dangerouslySetInnerHTML={{
            __html: `
              body > div:first-child { position: fixed !important; top: 0; left: 0; right: 0; bottom: 0; }
              [role="tablist"] [role="tab"] * { overflow: visible !important; }
              [role="heading"], [role="heading"] * { overflow: visible !important; }
              ${HIDE_UNTIL_READY}
            `,
          }}
        />
      </head>
      <body
        style={{
          margin: 0,
          height: "100%",
          overflow: "hidden",
          display: "flex",
          flexDirection: "column",
        }}
      >
        {children}
      </body>
    </html>
  );
}
