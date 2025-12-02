# ================================================================================
# ANTI-FLICKERING CONFIGURATION GUIDE
# ================================================================================
# This guide explains how to prevent multiple session creation due to detection
# flickering (when the model briefly loses then re-detects the car).
#
# Problem: You had 7 sessions created for 1 actual parking session because the
# model intermittently lost detection for a few seconds.
#
# Solution: Multi-layered defense against false exits
# ================================================================================

# ----------------------------------------
# Layer 1: Exit Patience (Time-Based)
# ----------------------------------------
# How long to wait after FIRST no-detection before confirming exit
# 
# Default: 5 seconds
# Recommended: 15-30 seconds (for stable sessions)
# 
# Trade-off:
# - Lower value = Faster exit detection, but more false exits
# - Higher value = More stable sessions, but slower exit detection
#
EXIT_PATIENCE_SECONDS=20


# ----------------------------------------
# Layer 2: Consecutive Frame Requirement
# ----------------------------------------
# How many CONSECUTIVE "no detection" frames required before STARTING exit patience
# This is your PRIMARY defense against flickering!
# 
# At 3 FPS:
# - 3 frames = 1 second of continuous no-detection required
# - 5 frames = 1.67 seconds
# - 10 frames = 3.33 seconds
# 
# Default: 3 frames
# Recommended: 5-10 frames (prevents brief flickering)
#
# How it works:
# 1. Car detected → OCCUPIED state
# 2. No detection #1 → Counter = 1 (still OCCUPIED, no action)
# 3. No detection #2 → Counter = 2 (still OCCUPIED, no action)
# 4. Detected again → Counter reset to 0 (flickering prevented!)
# 5. No detection #1 → Counter = 1 (cycle repeats)
# ... OR ...
# 1. No detection #1, #2, #3, #4, #5 → Counter = 5
# 2. Threshold met → Start EXIT_PATIENCE timer
# 3. Wait 20 seconds → Confirm exit
#
MIN_CONSECUTIVE_NO_DETECTIONS_FOR_EXIT=5


# ----------------------------------------
# Layer 3: Entry Patience (Prevent False Entries)
# ----------------------------------------
# How long car must be detected before confirming entry
# Prevents passing vehicles from creating sessions
#
ENTRY_PATIENCE_SECONDS=3


# ================================================================================
# RECOMMENDED CONFIGURATIONS BY USE CASE
# ================================================================================

# ------------------------------
# Use Case 1: STABLE SESSIONS (Most Common)
# ------------------------------
# Goal: Prevent flickering from creating multiple sessions
# Acceptable: Slightly slower exit detection
#
# ENTRY_PATIENCE_SECONDS=3
# MIN_CONSECUTIVE_NO_DETECTIONS_FOR_EXIT=5
# EXIT_PATIENCE_SECONDS=20
#
# Total exit delay: ~1.67 seconds (5 frames) + 20 seconds = ~22 seconds
# This means a car must be continuously absent for 22 seconds before exit confirms


# ------------------------------
# Use Case 2: FAST TURNOVER BAYS
# ------------------------------
# Goal: Quick exit detection for high-turnover bays (e.g., drive-through)
# Risk: Some flickering may cause false sessions
#
# ENTRY_PATIENCE_SECONDS=2
# MIN_CONSECUTIVE_NO_DETECTIONS_FOR_EXIT=3
# EXIT_PATIENCE_SECONDS=10
#
# Total exit delay: ~1 second + 10 seconds = ~11 seconds


# ------------------------------
# Use Case 3: MAXIMUM STABILITY
# ------------------------------
# Goal: Absolutely zero false sessions, parking lot with long stays
# Acceptable: Slower exit detection
#
# ENTRY_PATIENCE_SECONDS=5
# MIN_CONSECUTIVE_NO_DETECTIONS_FOR_EXIT=10
# EXIT_PATIENCE_SECONDS=30
#
# Total exit delay: ~3.33 seconds + 30 seconds = ~33 seconds


# ================================================================================
# TROUBLESHOOTING
# ================================================================================

# Symptom: Still getting multiple sessions
# Solution: Increase MIN_CONSECUTIVE_NO_DETECTIONS_FOR_EXIT to 10 or 15
#
# Symptom: Exit detection too slow
# Solution: Reduce EXIT_PATIENCE_SECONDS to 10-15
#
# Symptom: Passing vehicles creating sessions
# Solution: Increase ENTRY_PATIENCE_SECONDS to 5
#
# Symptom: Model confidence too low, missing detections
# Solution: Lower DETECTION_CONFIDENCE (see ai_worker settings)


# ================================================================================
# MONITORING & VALIDATION
# ================================================================================
# After applying changes:
# 1. Restart pipeline: python main.py
# 2. Watch logs for: "flickering protection" messages
# 3. Check database for session count reduction
# 4. Monitor entry/exit snapshots for correct timing
#
# Expected log sequence for successful flickering prevention:
#   Bay 3: No detection 1/5 (flickering protection)
#   Bay 3: No detection 2/5 (flickering protection)
#   Bay 3: Car detected again, canceling exit  ← PREVENTED FALSE EXIT!
#   Bay 3: No detection 1/5 (flickering protection)
#   ...
