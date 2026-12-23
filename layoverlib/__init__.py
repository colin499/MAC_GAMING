"""Layover's code. The `layover` script next to this folder is the command; it loads these modules:

  core          constants, configuration, messages, downloads and facts about this Mac
  pepatch       Adds missing function names to a Wine DLL (export aliases)
  wineenv       Wine: the environment a game runs in, the registry, the engine's assembly and the Steam web-helper wrapper
  steamdata     What Steam knows: its text and binary data files, the library, cover art and the compatibility cache
  compatcheck   Controller detection and the compatibility verdict for a game
  gameprofiles  Per-game profiles (known fixes and settings) and the battery profiles
  shaderfix     Shader fixes: typed views rewritten to raw ones, and Spider-Man 2's pool-fix shaders
  watchdog      The game watchdog (`layover watch`): follows a running game, logs it and reacts
  commands      The commands behind `layover <command>`
  macapp        Building Layover.app, the Finder app
  startcheck    The start-up check (`layover check <game>`): start a game, watch its first minute, close it
  cli           The command line: the argument parser and main()

A name that lives in another module is written module.NAME (core.ROOT, wineenv.make_env).
"""
