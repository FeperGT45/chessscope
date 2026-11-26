# ChessScope for Windows

ChessScope reads a chessboard on your screen and displays a suggested move from Stockfish 19 on top of it. Screen recognition and engine analysis run on your computer. The interface is in Russian.

## Install

1. Install [64-bit Python 3.12 for Windows](https://www.python.org/downloads/windows/), including Tcl/Tk and the Python Launcher.
2. [Download the ZIP](https://github.com/FeperGT45/chessscope/archive/refs/heads/main.zip) and extract it.
3. Open **Start.cmd** from the extracted folder. The first run needs an internet connection to install Python dependencies and download the official Stockfish archive.

## Start using it

1. Use **Выбрать окно** to pick a window, or use the whole screen.
2. Click **Выделить доску** or press **Ctrl+Alt+B** and drag around the board. The rectangle may include surrounding controls.
3. For an unfamiliar piece set, select which color is at the bottom, open the starting position, and choose **Обучить тему**. Give the theme a name and select the board again.
4. **Быстрые стрелки** enables the early red hint. The gold arrow shows the result after the selected search duration.
5. **Ctrl+Alt+A** toggles autoplay. Set your color under **Я играю**. The game window must be active. If promotion opens a picker, choose the piece before enabling autoplay again.

**Учебная доска** opens a practice board for checking capture. Use **Считать заново** if the position goes out of sync. If window capture is blank, switch the source to **Весь экран**.

ChessScope is distributed under [GNU GPLv3](../LICENSE). See the [main README](../README.md#лицензия-и-компоненты) for third-party credits.
