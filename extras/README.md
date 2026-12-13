# Extras: kept, not installed

These are not part of Micron OS's default install. They were moved here, not
deleted, when Micron OS became an OS with no built-in AI and only the normal
apps any OS ships.

    extras/apps/coach     workout coach      (needs an assistant)
    extras/apps/mentor    learning thread    (needs an assistant)
    extras/apps/claude    Claude API chat    (needs your own API key)
    extras/apps/map       the marking map    (loads MapLibre from unpkg.com, which
                                              the OS's security policy now blocks)
    extras/apps/browser   in-window browser  (most sites refuse to load in a frame;
                                              Google Chrome replaces it)

To install one anyway, copy its folder into `apps/`. Apps that load code from
the internet will not run under the default Content-Security-Policy.
