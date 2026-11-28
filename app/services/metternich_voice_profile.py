"""Shared voice identity and pacing; no model or network client is loaded here.

An American male narrator approximation, not a clone of ISAB's classic Ryan
voice. Keep the online, local and browser paths consistent with that request.
"""

STYLE = 'classic-american-narrator-1'
LOCALE = 'en-US'
ONLINE_VOICE = 'en-US-GuyNeural'
ONLINE_ID = 'edge-guy'
ONLINE_RATE = '-8%'
ONLINE_PITCH = '+0Hz'
ONLINE_LABEL = 'Guy - American male, classic narrator delivery (online; local fallback)'
LOCAL_VOICE = 'am_michael'
LOCAL_LANGUAGE = 'en-us'
LOCAL_SPEED = 0.94
LOCAL_LABEL = 'Michael - American male, classic narrator delivery (local)'
