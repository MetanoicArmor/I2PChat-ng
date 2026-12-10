#pragma once

#include <boost/asio/any_io_executor.hpp>
#include <boost/asio/awaitable.hpp>
#include <boost/asio/ip/tcp.hpp>
#include <boost/asio/steady_timer.hpp>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <deque>
#include <functional>
#include <memory>
#include <string>

#include "i2pchat/bytes.hpp"
#include "i2pchat/session/peer_session.hpp"

/// One live connection to one peer, with the I/O attached.
///
/// `session::PeerSession` is the protocol; `PeerLink` is the plumbing around it:
/// a read loop, a serialized write queue, keepalives, and the two timeouts that
/// keep a half-dead I2P tunnel from looking healthy forever.
///
/// Every callback runs on the link's executor, in the read loop's coroutine —
/// never concurrently with itself. A callback may call `send` and `close`; it
/// must not block.
namespace i2pchat::runtime {

namespace asio = boost::asio;

/// Ping often enough to notice a dead tunnel, rarely enough to spare SAM.
/// A tunnel rebuild can sit silent for a minute or two, so the liveness
/// deadline is several keepalive rounds, not one. Handshake matches the
/// desktop client: I2P plus a TOFU prompt often takes longer than 45s.
inline constexpr std::chrono::seconds kKeepaliveInterval{20};
inline constexpr std::chrono::seconds kPeerTimeout{180};
inline constexpr std::chrono::seconds kHandshakeTimeout{90};

struct PeerLinkConfig {
    session::PeerSessionConfig session;
    std::chrono::seconds keepalive_interval = kKeepaliveInterval;
    std::chrono::seconds peer_timeout = kPeerTimeout;
    std::chrono::seconds handshake_timeout = kHandshakeTimeout;
};

/// Received application frame, after decryption.
struct PeerFrame {
    char msg_type = 0;
    std::uint64_t msg_id = 0;
    Bytes payload;

    [[nodiscard]] std::string text() const {
        return std::string(reinterpret_cast<const char*>(payload.data()), payload.size());
    }
};

class PeerLink : public std::enable_shared_from_this<PeerLink> {
public:
    struct Callbacks {
        /// A decrypted application frame arrived. Keepalives are handled
        /// internally and are not reported here.
        std::function<void(PeerLink&, const PeerFrame&)> on_frame;
        /// The channel became secure. Nothing may be sent before this.
        std::function<void(PeerLink&)> on_established;
        /// The link is finished, for any reason: peer hung up, protocol
        /// violation, timeout, or a local `close`. Fires exactly once.
        std::function<void(PeerLink&, const std::string& reason)> on_closed;
    };

    /// Takes ownership of an already-connected stream. `prebuffered` carries the
    /// bytes that arrived alongside the SAM reply line; feeding them before the
    /// first read is what keeps an inbound peer's identity preface intact.
    static std::shared_ptr<PeerLink> create(asio::ip::tcp::socket socket,
                                            Bytes prebuffered, PeerLinkConfig config,
                                            Callbacks callbacks);

    PeerLink(const PeerLink&) = delete;
    PeerLink& operator=(const PeerLink&) = delete;

    /// Sends the identity preface and starts the read, keepalive and timeout
    /// loops. Returns immediately; everything after this is callback-driven.
    void start();

    /// Queues an application frame onto the serialized outbox (text and file
    /// chunks share one drain loop, so a live send during a file transfer cannot
    /// interleave mid-write on the socket). Silently dropped once the link is
    /// closed, which is the only sane behaviour for a fire-and-forget send on a
    /// connection the caller cannot hold a lock on.
    void send(char msg_type, ByteView payload, std::uint64_t msg_id);
    void send_text(char msg_type, std::string_view payload, std::uint64_t msg_id) {
        send(msg_type, as_bytes(payload), msg_id);
    }

    /// Sends `__SIGNAL__:`-prefixed control text in an `S` frame.
    void send_signal(std::string_view signal_payload, std::uint64_t msg_id = 0);

    /// Sends QUIT, then tears the link down.
    void close_gracefully();

    /// Tears the link down now. `reason` is reported to `on_closed`.
    void close(std::string reason = "local close");

    /// Finish a Deferred TOFU after FINISHED. Returns false if nothing was waiting.
    bool complete_deferred_trust(bool accept);

    [[nodiscard]] bool secure() const noexcept { return peer_.secure(); }
    [[nodiscard]] bool closed() const noexcept { return closed_; }
    [[nodiscard]] bool awaiting_trust() const noexcept { return peer_.awaiting_trust(); }
    [[nodiscard]] session::PeerState state() const noexcept { return peer_.state(); }
    [[nodiscard]] const std::string& peer_addr() const noexcept {
        return peer_.peer_addr();
    }
    [[nodiscard]] session::ConnectionDirection direction() const noexcept {
        return config_.session.direction;
    }
    /// File/image frames still waiting to be written. Keep this small so text
    /// and pings are not stuck behind a whole file already handed to i2pd.
    [[nodiscard]] std::size_t normal_outbox_depth() const noexcept {
        return outbox_normal_.size();
    }
    /// True while frames are queued or a socket write is in flight.
    [[nodiscard]] bool outbox_pending() const noexcept {
        return writing_.load(std::memory_order_acquire) || !outbox_high_.empty() ||
               !outbox_normal_.empty();
    }
    /// Wait until the outbox is fully drained or the link closes.
    [[nodiscard]] asio::awaitable<bool> wait_outbox_idle();

    /// Steady-clock time of the last byte received, for staleness checks.
    [[nodiscard]] std::chrono::steady_clock::time_point last_seen() const noexcept {
        return last_seen_;
    }
    [[nodiscard]] asio::any_io_executor executor() { return socket_.get_executor(); }

private:
    PeerLink(asio::ip::tcp::socket socket, Bytes prebuffered, PeerLinkConfig config,
             Callbacks callbacks);

    asio::awaitable<void> read_loop();
    asio::awaitable<void> keepalive_loop();
    asio::awaitable<void> handshake_guard();
    /// Drains the outbox. At most one instance runs at a time, which is what
    /// serializes writes on the socket.
    asio::awaitable<void> drain_outbox();

    /// Applies the session's actions: writes, deliveries, teardown. Returns
    /// false once the link is finished.
    bool apply(const session::SessionActions& actions);
    /// Queues a wire frame. `high_priority` frames (U text, S signals, P pings)
    /// drain ahead of normal file/image chunks so chat and online status stay
    /// alive mid-transfer.
    void enqueue(Bytes bytes, bool high_priority = false);
    void finish(std::string reason);

    asio::ip::tcp::socket socket_;
    Bytes prebuffered_;
    PeerLinkConfig config_;
    Callbacks callbacks_;
    session::PeerSession peer_;
    asio::steady_timer keepalive_timer_;
    asio::steady_timer handshake_timer_;
    std::deque<Bytes> outbox_high_;
    std::deque<Bytes> outbox_normal_;
    std::chrono::steady_clock::time_point last_seen_;
    std::uint64_t next_keepalive_id_ = 1;
    bool started_ = false;
    bool closed_ = false;
    std::atomic<bool> writing_{false};
};

}  // namespace i2pchat::runtime
