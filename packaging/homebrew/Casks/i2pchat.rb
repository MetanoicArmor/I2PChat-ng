cask "i2pchat" do
  version "1.8.0" # update to the first published WISP release

  on_arm do
    sha256 "0000000000000000000000000000000000000000000000000000000000000000" # placeholder: run packaging/refresh-checksums.sh

    url "https://github.com/papanya02/wisp/releases/download/v#{version}/WISP-macOS-arm64-v#{version}.zip"

    # build-macos.sh packs with `ditto --keepParent` → zip root is WISP-macOS-*-bundle/
    app "WISP-macOS-arm64-bundle/WISP.app"
  end
  on_intel do
    sha256 "0000000000000000000000000000000000000000000000000000000000000000" # placeholder: run packaging/refresh-checksums.sh

    url "https://github.com/papanya02/wisp/releases/download/v#{version}/WISP-macOS-x64-v#{version}.zip"

    app "WISP-macOS-x64-bundle/WISP.app"
  end

  name "WISP"
  desc "Standalone privacy-first messenger on the I2P network"
  homepage "https://github.com/papanya02/wisp"

  depends_on macos: :big_sur

  caveats <<~EOS
    Textual TUI only: install the separate cask `i2pchat-tui`, or use WISP.app/Contents/MacOS/WISP-tui inside this bundle.
  EOS
end
