on run argv
    set launchCommand to item 1 of argv
    tell application id "com.apple.Terminal"
        if item 2 of argv is "window" or (count of windows) is 0 then
            do script launchCommand
        else
            try
                -- Raw event also compiles against older Terminal dictionaries.
                «event trmxdstb» launchCommand
            on error number -1708
                -- Older Terminal versions need UI scripting for Command-T.
                activate
                -- Some Terminal versions expose grouped tabs as separate scripting windows.
                set oldTabGroups to tty of every tab of every window
                set previousTTYs to {}
                repeat with tabGroup in oldTabGroups
                    set previousTTYs to previousTTYs & contents of tabGroup
                end repeat
                tell application "System Events" to tell process "Terminal" to keystroke "t" using command down
                repeat 40 times
                    set targetTab to selected tab of front window
                    if tty of targetTab is not in previousTTYs then
                        do script launchCommand in targetTab
                        return
                    end if
                    delay 0.05
                end repeat
                error "Could not identify the new Terminal tab."
            end try
        end if
        activate
    end tell
end run
