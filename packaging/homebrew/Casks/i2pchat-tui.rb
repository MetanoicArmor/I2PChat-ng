cask "i2pchat-tui" do
  version "1.8.0" # update to the first published WISP release

  on_arm do
    sha256 "0000000000000000000000000000000000000000000000000000000000000000" # placeholder: run packaging/refresh-checksums.sh

    url "https://github.com/papanya02/wisp/releases/download/v#{version}/WISP-macOS-arm64-tui-v#{version}.zip"
  end
  on_intel do
    sha256 "0000000000000000000000000000000000000000000000000000000000000000" # placeholder: run packaging/refresh-checksums.sh

    url "https://github.com/papanya02/wisp/releases/download/v#{version}/WISP-macOS-x64-tui-v#{version}.zip"
  end

  name "WISP TUI"
  desc "Terminal UI (Textual) for WISP — no PyQt GUI binary"
  homepage "https://github.com/papanya02/wisp"

  depends_on macos: :big_sur

  binary "i2pchat-tui"
  artifact "WISP", target: "#{HOMEBREW_PREFIX}/opt/i2pchat-tui/WISP"

  caveats <<~EOS
    The launcher is copied to your PATH; the PyInstaller bundle is under
    #{HOMEBREW_PREFIX}/opt/i2pchat-tui/WISP
    Run: i2pchat-tui [optional profile name]
  EOS
end
