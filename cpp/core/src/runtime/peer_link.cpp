#include "i2pchat/runtime/peer_link.hpp"

#include <boost/asio/co_spawn.hpp>
#include <boost/asio/detached.hpp>
#include <boost/asio/redirect_error.hpp>
#include <boost/asio/use_awaitable.hpp>
#include <boost/asio/write.hpp>
#include <array>
#include <utility>

#include "i2pchat/protocol/signals.hpp"

namespace i2pchat::runtime {
namespace {

constexpr std::size_t kReadBuffer = 16 * 1024;

}  // namespace

PeerLink::PeerLink(asio::ip::tcp::socket socket, Bytes prebuffered,
                   PeerLinkConfig config, Callbacks callbacks)
    : socket_(std::move(socket)),
      prebuffered_(std::move(prebuffered)),
      config_(std::move(config)),
      callbacks_(std::move(callbacks)),
      peer_(config_.session),
      keepalive_timer_(socket_.get_executor()),
      handshake_timer_(socket_.get_executor()),
      last_seen_(std::chrono::steady_clock::now()) {}

std::shared_ptr<PeerLink> PeerLink::create(asio::ip::tcp::socket socket,
                                           Bytes prebuffered, PeerLinkConfig config,
                                           Callbacks callbacks) {
    return std::shared_ptr<PeerLink>(new PeerLink(std::move(socket),
                                                  std::move(prebuffered),
                                                  std::move(config),
                                                  std::move(callbacks)));
}

void PeerLink::start() {
    if (started_ || closed_) {
        return;
    }
    started_ = true;

    boost::system::error_code ignored;
    socket_.set_option(asio::ip::tcp::no_delay(true), ignored);

    if (!apply(peer_.on_stream_open())) {
        return;
    }

    auto self = shared_from_this();
    asio::co_spawn(socket_.get_executor(), [self] { return self->read_loop(); },
                   asio::detached);
    asio::co_spawn(socket_.get_executor(), [self] { return self->keepalive_loop(); },
                   asio::detached);
    asio::co_spawn(socket_.get_executor(), [self] { return self->handshake_guard(); },
                   asio::detached);
}

void PeerLink::send(char msg_type, ByteView payload, std::uint64_t msg_id) {
    if (closed_ || !peer_.secure()) {
        return;
    }
    try {
        // Text (U), signals (S, including delivery ACK) and keepalives (P) jump
        // ahead of file chunks so a mid-transfer chat message is not stuck
        // behind D/G frames and the peer still sees online pings.
        const bool high = (msg_type == 'U' || msg_type == 'S' || msg_type == 'P');
        enqueue(peer_.send_message(msg_type, payload, msg_id), high);
    } catch (const std::exception& error) {
        finish(std::string("send failed: ") + error.what());
    }
}

void PeerLink::send_signal(std::string_view signal_payload, std::uint64_t msg_id) {
    const std::string body = protocol::signal_body(signal_payload);
    send('S', as_bytes(body), msg_id);
}

void PeerLink::close_gracefully() {
    if (!closed_ && peer_.secure()) {
        send_signal(protocol::build_quit());
    }
    close("local quit");
}

void PeerLink::close(std::string reason) { finish(std::move(reason)); }

bool PeerLink::complete_deferred_trust(bool accept) {
    if (closed_ || !peer_.awaiting_trust()) {
        return false;
    }
    return apply(peer_.resolve_deferred_trust(accept));
}

void PeerLink::enqueue(Bytes bytes, bool high_priority) {
    if (closed_ || bytes.empty()) {
        return;
    }
    if (high_priority) {
        outbox_high_.push_back(std::move(bytes));
    } else {
        outbox_normal_.push_back(std::move(bytes));
    }
    if (writing_.exchange(true, std::memory_order_acq_rel)) {
        return;
    }
    auto self = shared_from_this();
    asio::co_spawn(socket_.get_executor(), [self] { return self->drain_outbox(); },
                   asio::detached);
}

asio::awaitable<bool> PeerLink::wait_outbox_idle() {
    while (outbox_pending() && !closed_) {
        asio::steady_timer timer(socket_.get_executor());
        timer.expires_after(std::chrono::milliseconds(5));
        boost::system::error_code ignored;
        co_await timer.async_wait(asio::redirect_error(asio::use_awaitable, ignored));
    }
    co_return !closed_;
}

asio::awaitable<void> PeerLink::drain_outbox() {
    // One drainer at a time (writing_). After draining, clear writing_ only when
    // the queue is still empty so an enqueue cannot strand frames.
    for (;;) {
        while (!closed_ && (!outbox_high_.empty() || !outbox_normal_.empty())) {
            Bytes frame;
            if (!outbox_high_.empty()) {
                frame = std::move(outbox_high_.front());
                outbox_high_.pop_front();
            } else {
                frame = std::move(outbox_normal_.front());
                outbox_normal_.pop_front();
            }
            boost::system::error_code error;
            co_await asio::async_write(socket_, asio::buffer(frame),
                                       asio::redirect_error(asio::use_awaitable, error));
            if (error) {
                writing_.store(false, std::memory_order_release);
                finish("write failed: " + error.message());
                co_return;
            }
        }
        if (closed_) {
            writing_.store(false, std::memory_order_release);
            co_return;
        }
        writing_.store(false, std::memory_order_release);
        if (closed_) {
            co_return;
        }
        if (outbox_high_.empty() && outbox_normal_.empty()) {
            co_return;
        }
        if (writing_.exchange(true, std::memory_order_acq_rel)) {
            co_return;
        }
    }
}

bool PeerLink::apply(const session::SessionActions& actions) {
    for (const session::SessionAction& action : actions) {
        switch (action.kind) {
            case session::SessionAction::Kind::Send:
                enqueue(action.bytes);
                break;
            case session::SessionAction::Kind::Established:
                handshake_timer_.cancel();
                if (callbacks_.on_established) {
                    callbacks_.on_established(*this);
                }
                break;
            case session::SessionAction::Kind::AwaitingTrust:
                // Wake handshake_guard so it switches to the longer TOFU window.
                handshake_timer_.cancel();
                break;
            case session::SessionAction::Kind::Deliver: {
                // Keepalives are transport bookkeeping; the read loop has
                // already refreshed `last_seen_` for them.
                if (action.msg_type == 'P' || action.msg_type == 'O') {
                    break;
                }
                if (callbacks_.on_frame) {
                    PeerFrame frame;
                    frame.msg_type = action.msg_type;
                    frame.msg_id = action.msg_id;
                    frame.payload = action.bytes;
                    callbacks_.on_frame(*this, frame);
                }
                break;
            }
            case session::SessionAction::Kind::Disconnect:
                finish(action.reason.empty() ? "peer disconnect" : action.reason);
                return false;
        }
        if (closed_) {
            return false;
        }
    }
    return !closed_;
}

asio::awaitable<void> PeerLink::read_loop() {
    if (!prebuffered_.empty()) {
        const Bytes initial = std::move(prebuffered_);
        prebuffered_.clear();
        try {
            if (!apply(peer_.on_bytes(ByteView(initial)))) {
                co_return;
            }
        } catch (const std::exception& error) {
            finish(std::string("protocol error: ") + error.what());
            co_return;
        }
    }

    std::array<Byte, kReadBuffer> buffer{};
    while (!closed_) {
        boost::system::error_code error;
        const std::size_t read = co_await socket_.async_read_some(
            asio::buffer(buffer), asio::redirect_error(asio::use_awaitable, error));
        if (error) {
            finish(error == asio::error::eof ? "peer closed the stream"
                                             : "read failed: " + error.message());
            co_return;
        }
        last_seen_ = std::chrono::steady_clock::now();
        try {
            if (!apply(peer_.on_bytes(ByteView(buffer.data(), read)))) {
                co_return;
            }
        } catch (const std::exception& failure) {
            // A framing or crypto violation is fatal by design: the reference
            // implementation never tries to resynchronize a broken channel.
            finish(std::string("protocol error: ") + failure.what());
            co_return;
        }
    }
}

asio::awaitable<void> PeerLink::keepalive_loop() {
    while (!closed_) {
        keepalive_timer_.expires_after(config_.keepalive_interval);
        boost::system::error_code error;
        co_await keepalive_timer_.async_wait(
            asio::redirect_error(asio::use_awaitable, error));
        if (error || closed_) {
            co_return;
        }
        if (!peer_.secure()) {
            continue;
        }
        if (std::chrono::steady_clock::now() - last_seen_ > config_.peer_timeout) {
            finish("peer timed out");
            co_return;
        }
        try {
            // High priority: a file filling the normal outbox must not swallow pings.
            enqueue(peer_.build_keepalive(next_keepalive_id_++), true);
        } catch (const std::exception& failure) {
            finish(std::string("keepalive failed: ") + failure.what());
            co_return;
        }
    }
}

asio::awaitable<void> PeerLink::handshake_guard() {
    // Wire handshake uses handshake_timeout; TOFU dialog gets a longer window
    // so Accept after FINISHED can still complete the inbound dial.
    constexpr auto kTrustDialogTimeout = std::chrono::minutes(5);
    while (!closed_ && !peer_.secure()) {
        const auto timeout =
            peer_.awaiting_trust() ? kTrustDialogTimeout : config_.handshake_timeout;
        handshake_timer_.expires_after(timeout);
        boost::system::error_code error;
        co_await handshake_timer_.async_wait(
            asio::redirect_error(asio::use_awaitable, error));
        if (closed_ || peer_.secure()) {
            co_return;
        }
        if (error) {
            // Cancelled to switch phase (e.g. entered AwaitingTrust) — loop.
            continue;
        }
        finish(peer_.awaiting_trust() ? "trust decision timed out"
                                      : "handshake timed out");
        co_return;
    }
}

void PeerLink::finish(std::string reason) {
    if (closed_) {
        return;
    }
    closed_ = true;
    writing_.store(false, std::memory_order_release);

    boost::system::error_code ignored;
    socket_.shutdown(asio::ip::tcp::socket::shutdown_both, ignored);
    socket_.close(ignored);
    keepalive_timer_.cancel();
    handshake_timer_.cancel();
    outbox_high_.clear();
    outbox_normal_.clear();

    if (callbacks_.on_closed) {
        callbacks_.on_closed(*this, reason);
    }
}

}  // namespace i2pchat::runtime
