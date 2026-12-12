on run argv
    tell application id "com.mitchellh.ghostty"
        set cfg to new surface configuration
        set initial input of cfg to (item 1 of argv) & linefeed
        if item 2 of argv is "tab" and (count of windows) > 0 then
            new tab in (front window) with configuration cfg
        else
            new window with configuration cfg
        end if
        activate
    end tell
end run
