on run argv
    set launchCommand to item 1 of argv
    tell application id "com.googlecode.iterm2"
        if item 2 of argv is "tab" and (count of windows) > 0 then
            tell current window to set targetTab to (create tab with default profile)
            set targetSession to current session of targetTab
        else
            set targetWindow to (create window with default profile)
            set targetSession to current session of targetWindow
        end if
        tell targetSession to write text launchCommand
        activate
    end tell
end run
