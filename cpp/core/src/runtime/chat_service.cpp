#include "i2pchat/runtime/chat_service.hpp"

#include "i2pchat/runtime/identity.hpp"

#include <boost/asio/co_spawn.hpp>
#include <boost/asio/detached.hpp>
#include <boost/asio/redirect_error.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/use_awaitable.hpp>
#include <algorithm>
#include <charconv>
#include <chrono>
#include <cstdlib>
#include <limits>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <stdexcept>
#include <string_view>
#include <utility>

#include "i2pchat/blindbox/state.hpp"
#include "i2pchat/encoding.hpp"
#include "i2pchat/crypto.hpp"
#include "i2pchat/groups/invite.hpp"
#include "i2pchat/groups/store.hpp"
#include "i2pchat/groups/wire.hpp"
#include "i2pchat/protocol/codec.hpp"
#include "i2pchat/protocol/signals.hpp"
#include "i2pchat/protocol/text_chunking.hpp"
#include "i2pchat/sam/destination.hpp"
#include "i2pchat/session/peer_session.hpp"
#include "i2pchat/storage/contacts.hpp"
#include "i2pchat/storage/keyring.hpp"
#include "i2pchat/storage/profile_dat.hpp"

namespace i2pchat::runtime {
namespace {

/// Stable markers matching `i2pchat.presentation.reply_format` (not localized).
constexpr std::string_view kDeletedReplyAuthor = "[deleted]";
constexpr std::string_view kDeletedReplyMarker = "Original message deleted";
constexpr std::size_t kReplySummaryMax = 120;

bool is_seal_id(std::string_view id) {
    if (id.size() != 37 || id.rfind("seal_", 0) != 0) {
        return false;
    }
    for (const char ch : id.substr(5)) {
        const bool hex = (ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f');
        if (!hex) {
            return false;
        }
    }
    return true;
}

void remove_seal_sidecars(const std::filesystem::path& dir) {
    std::error_code ec;
    if (!std::filesystem::is_directory(dir, ec)) {
        return;
    }
    for (const auto& entry : std::filesystem::directory_iterator(dir, ec)) {
        if (entry.path().extension() == ".sealstate") {
            std::filesystem::remove(entry.path(), ec);
        }
    }
}

/// True when `file` is strictly inside `root` after resolving `.` and symlinks.
bool path_inside_directory(const std::filesystem::path& root, const std::filesystem::path& file) {
    std::error_code error;
    const std::filesystem::path canon_root = std::filesystem::weakly_canonical(root, error);
    if (error || canon_root.empty()) {
        return false;
    }
    error.clear();
    const std::filesystem::path canon_file = std::filesystem::weakly_canonical(file, error);
    if (error || canon_file.empty() || canon_file == canon_root) {
        return false;
    }
    const std::string root_text = canon_root.string();
    const std::string file_text = canon_file.string();
    const std::string prefix = root_text + std::string(1, std::filesystem::path::preferred_separator);
    return file_text.rfind(prefix, 0) == 0 || file_text.rfind(root_text + "/", 0) == 0;
}

std::string trim_copy(std::string_view text) {
    while (!text.empty() && (text.front() == ' ' || text.front() == '\t')) {
        text.remove_prefix(1);
    }
    while (!text.empty() &&
           (text.back() == ' ' || text.back() == '\t' || text.back() == '\r' || text.back() == '\n')) {
        text.remove_suffix(1);
    }
    return std::string(text);
}

void remove_regular_file(const std::filesystem::path& path) {
    std::error_code error;
    if (!std::filesystem::is_regular_file(path, error)) {
        return;
    }
    std::filesystem::remove(path, error);
}

/// Delete a received file or picture named by a history row, and only when the
/// path is inside the profile cache. The sender's original path is not.
void purge_history_attachment(const storage::HistoryEntry& entry,
                              const std::filesystem::path& downloads,
                              const std::filesystem::path& images) {
    const std::string& text = entry.text;
    std::string_view body;
    if (text.rfind("[file] ", 0) == 0) {
        body = std::string_view(text).substr(7);
    } else if (text.rfind("[image] ", 0) == 0) {
        body = std::string_view(text).substr(8);
    } else {
        return;
    }
    const std::string rest = trim_copy(body);
    if (rest.empty()) {
        return;
    }
    if (text.rfind("[file] ", 0) == 0 && rest.find('/') == std::string::npos &&
        rest.find('\\') == std::string::npos) {
        const auto space = rest.find(' ');
        if (space == std::string::npos) {
            return;
        }
        const std::string id = rest.substr(0, space);
        if (!is_seal_id(id)) {
            return;
        }
        const std::filesystem::path bin = downloads / (id + ".bin");
        if (path_inside_directory(downloads, bin)) {
            remove_regular_file(bin);
        }
        return;
    }
    const std::filesystem::path candidate(rest);
    if (path_inside_directory(downloads, candidate) || path_inside_directory(images, candidate)) {
        remove_regular_file(candidate);
    }
}

std::string summarize_for_reply(std::string_view text, std::string_view attachment_name) {
    std::string raw;
    if (!attachment_name.empty()) {
        raw.assign(attachment_name);
        while (!raw.empty() && (raw.front() == ' ' || raw.front() == '\t')) {
            raw.erase(raw.begin());
        }
        while (!raw.empty() && (raw.back() == ' ' || raw.back() == '\t')) {
            raw.pop_back();
        }
    } else {
        raw.reserve(text.size());
        bool space = false;
        for (char ch : text) {
            if (ch == '\r') {
                continue;
            }
            if (ch == '\n' || ch == '\t' || ch == ' ') {
                space = !raw.empty();
                continue;
            }
            if (space) {
                raw.push_back(' ');
                space = false;
            }
            raw.push_back(ch);
        }
    }
    if (raw.size() > kReplySummaryMax) {
        raw.resize(kReplySummaryMax - 1);
        while (!raw.empty() && (raw.back() == ' ' || raw.back() == '\t')) {
            raw.pop_back();
        }
        raw.push_back(static_cast<char>(0xE2));
        raw.push_back(static_cast<char>(0x80));
        raw.push_back(static_cast<char>(0xA6));  // …
    }
    return raw;
}

std::string attachment_name_hint(std::string_view text) {
    auto strip_prefix = [](std::string_view body, std::string_view prefix) -> std::string {
        if (body.size() < prefix.size() || body.substr(0, prefix.size()) != prefix) {
            return {};
        }
        std::string rest(body.substr(prefix.size()));
        while (!rest.empty() && (rest.front() == ' ' || rest.front() == '\t')) {
            rest.erase(rest.begin());
        }
        if (rest.empty()) {
            return {};
        }
        const auto slash = rest.find_last_of("/\\");
        if (slash != std::string::npos) {
            rest = rest.substr(slash + 1);
        }
        return rest;
    };
    if (auto name = strip_prefix(text, "[image] "); !name.empty()) {
        return name;
    }
    if (auto name = strip_prefix(text, "[file] "); !name.empty()) {
        return name;
    }
    return {};
}

bool quote_matches_source(std::string_view quoted, std::string_view source,
                          std::string_view attachment_name) {
    while (!quoted.empty() && quoted.back() == '\n') {
        quoted.remove_suffix(1);
    }
    while (!source.empty() && source.back() == '\n') {
        source.remove_suffix(1);
    }
    if (quoted.empty()) {
        return false;
    }
    if (quoted == source) {
        return true;
    }
    const std::string summary = summarize_for_reply(source, attachment_name);
    return !summary.empty() && quoted == summary;
}

bool parse_reply_quote(std::string_view text, std::string* author_out, std::string* quoted_out,
                       std::string* answer_out) {
    if (text.empty()) {
        return false;
    }
    std::size_t pos = 0;
    std::string author;
    if (text.size() >= 2 && text[0] == '@') {
        const auto nl = text.find('\n');
        const std::string_view first =
            nl == std::string_view::npos ? text : text.substr(0, nl);
        constexpr std::string_view kSuffix = " wrote:";
        if (first.size() > 1 + kSuffix.size() &&
            first.substr(first.size() - kSuffix.size()) == kSuffix) {
            author.assign(first.substr(1, first.size() - 1 - kSuffix.size()));
            pos = nl == std::string_view::npos ? text.size() : nl + 1;
        }
    }
    std::size_t quote_start = pos;
    std::size_t quote_end = pos;
    while (quote_end < text.size()) {
        const auto nl = text.find('\n', quote_end);
        const std::string_view line =
            nl == std::string_view::npos ? text.substr(quote_end)
                                        : text.substr(quote_end, nl - quote_end);
        if (line.empty() || line[0] != '>') {
            break;
        }
        quote_end = nl == std::string_view::npos ? text.size() : nl + 1;
    }
    if (quote_end == quote_start) {
        return false;
    }
    std::string quoted;
    std::size_t cursor = quote_start;
    while (cursor < quote_end) {
        const auto nl = text.find('\n', cursor);
        const std::string_view line =
            nl == std::string_view::npos || nl >= quote_end
                ? text.substr(cursor, quote_end - cursor)
                : text.substr(cursor, nl - cursor);
        if (!quoted.empty()) {
            quoted.push_back('\n');
        }
        if (line.size() >= 2 && line[0] == '>' && line[1] == ' ') {
            quoted.append(line.substr(2));
        } else if (!line.empty() && line[0] == '>') {
            quoted.append(line.substr(1));
        }
        if (nl == std::string_view::npos || nl >= quote_end) {
            break;
        }
        cursor = nl + 1;
    }
    std::size_t answer_pos = quote_end;
    while (answer_pos < text.size() &&
           (text[answer_pos] == '\n' || text[answer_pos] == '\r')) {
        ++answer_pos;
    }
    if (author_out != nullptr) {
        *author_out = std::move(author);
    }
    if (quoted_out != nullptr) {
        *quoted_out = std::move(quoted);
    }
    if (answer_out != nullptr) {
        answer_out->assign(text.substr(answer_pos));
    }
    return true;
}

std::string format_deleted_reply_quote(std::string_view answer) {
    std::string out = "@";
    out.append(kDeletedReplyAuthor);
    out.append(" wrote:\n> ");
    out.append(kDeletedReplyMarker);
    out.append("\n\n");
    while (!answer.empty() && (answer.front() == '\n' || answer.front() == '\r')) {
        answer.remove_prefix(1);
    }
    out.append(answer);
    return out;
}

bool scrub_reply_text_if_matches(std::string* text, std::string_view deleted_source,
                                 std::string_view attachment_name) {
    if (text == nullptr) {
        return false;
    }
    std::string author;
    std::string quoted;
    std::string answer;
    if (!parse_reply_quote(*text, &author, &quoted, &answer)) {
        return false;
    }
    if (author == kDeletedReplyAuthor || quoted == kDeletedReplyMarker) {
        return false;
    }
    if (!quote_matches_source(quoted, deleted_source, attachment_name)) {
        return false;
    }
    *text = format_deleted_reply_quote(answer);
    return true;
}

void scrub_replies_to_deleted(std::vector<storage::HistoryEntry>& entries,
                              std::string_view deleted_source) {
    const std::string att = attachment_name_hint(deleted_source);
    for (auto& entry : entries) {
        scrub_reply_text_if_matches(&entry.text, deleted_source, att);
    }
}

/// A destination in I2P-base64 is 516 characters or more; a base32 host is 52.
/// Nothing in between is a valid peer identifier, so the length decides.
constexpr std::size_t kMinDestinationLength = 300;

/// True when a SAM call failed because the router process or its socket is gone,
/// not because one peer handshake failed.
bool sam_transport_lost(std::string_view what) {
    static constexpr std::string_view kNeedles[] = {
        "refused",
        "reset",
        "Broken pipe",
        "End of file",
        "Connection aborted",
        "Software caused connection abort",
        "not open",
        "closed",
        "timed out",
        "unreachable",
        "Bad file descriptor",
        "Network is down",
        "Network is unreachable",
    };
    for (const std::string_view needle : kNeedles) {
        if (what.find(needle) != std::string_view::npos) {
            return true;
        }
    }
    return false;
}

std::int64_t unix_now() {
    return std::chrono::duration_cast<std::chrono::seconds>(
               std::chrono::system_clock::now().time_since_epoch())
        .count();
}

/// 20s, 40s, 80s, 160s, then 180s, plus up to a quarter so both sides of a
/// drop do not dial on the same tick. Matches auto_reconnect_delay in Python.
int auto_reconnect_seconds(unsigned attempt) {
    const unsigned step = std::max(1u, attempt);
    const unsigned shift = std::min(step - 1u, 4u);
    const int base = std::min(180, 20 * (1 << shift));
    const Bytes noise = crypto::random_bytes(1);
    const int span = base / 4;
    const int jitter = noise.empty() || span <= 0
                           ? 0
                           : static_cast<int>(noise[0] % static_cast<unsigned>(span + 1));
    return base + jitter;
}

std::string preview_of(const std::string& text) {
    // Measured in code points, like the contact book's own limit.
    std::string out;
    std::size_t points = 0;
    for (std::size_t index = 0; index < text.size() && points < storage::kPreviewMaxLength;) {
        const unsigned char lead = static_cast<unsigned char>(text[index]);
        std::size_t width = 1;
        if ((lead & 0xE0) == 0xC0) {
            width = 2;
        } else if ((lead & 0xF0) == 0xE0) {
            width = 3;
        } else if ((lead & 0xF8) == 0xF0) {
            width = 4;
        }
        width = std::min(width, text.size() - index);
        out.append(text, index, width);
        index += width;
        ++points;
    }
    return out;
}

std::string session_nickname(const std::string& profile) {
    const Bytes suffix = crypto::random_bytes(4);
    return "chat_" + profile + "_" + std::to_string(unix_now()) + "_" +
           encoding::hex_encode(ByteView(suffix));
}

bool live_link(const PeerLink* link, session::SessionManager& sessions,
               std::string_view peer_addr) {
    return link != nullptr && !link->closed() && link->secure() &&
           sessions.live_ready(peer_addr);
}

bool superseded_stream_close(std::string_view reason) {
    return reason == "replaced by a newer stream" || reason == "duplicate stream";
}

}  // namespace

/// Everything the service keeps for one peer while the process runs.
struct ChatService::Peer {
    std::string addr;
    std::shared_ptr<PeerLink> link;
    std::unique_ptr<transfer::IncomingTransfers> incoming;
    /// Cancelled to wake a `connect_peer` that is waiting on the handshake.
    std::shared_ptr<asio::steady_timer> connect_waiter;
    bool connect_succeeded = false;
    /// True from the start of a dial until it returns, including the SAM connect
    /// that happens before `connect_waiter` exists. A second dial waits this out
    /// instead of opening another stream.
    bool connect_inflight = false;
    /// Set once a secure channel existed this run. Cleared only by the user hanging up.
    bool had_secure = false;
    bool user_disconnected = false;
    bool auto_reconnect_inflight = false;
    /// The post-drop hold already elapsed once; the next send may use BlindBox.
    bool reconnect_grace_spent = false;
    unsigned auto_attempt = 0;
    std::shared_ptr<asio::steady_timer> auto_reconnect;
    /// One outgoing file/image transfer at a time; PeerLink outbox already
    /// serializes concurrent text frames with chunk writes.
    bool file_send_inflight = false;
    std::filesystem::path last_outgoing_file_source;
    std::string last_outgoing_file_name;
    std::uint64_t last_outgoing_file_size = 0;
    /// Bytes actually read and queued for this outbound file. FILE_RESUME
    /// cannot ask for anything past this, and a finished send clears it.
    std::uint64_t last_outgoing_bytes_sent = 0;
    std::filesystem::file_time_type last_outgoing_mtime{};
    bool last_outgoing_resumable = false;
    /// Set when the local user aborts an outbound file. The send loop stops
    /// reading on the next chunk.
    bool outgoing_file_cancel = false;
    /// Message id of the last outbound F/G offer on this peer (for queue ACK).
    std::uint64_t last_file_offer_msg_id = 0;
    /// Bytes the peer reported via FILE_PROGRESS for the active outbound file.
    std::uint64_t outbound_peer_received = 0;
    std::string outbound_peer_received_name;
};

std::string_view delivery_state_name(DeliveryState state) {
    switch (state) {
        case DeliveryState::Sent:
            return "sent";
        case DeliveryState::Delivered:
            return "delivered";
        case DeliveryState::Queued:
            return "queued";
        case DeliveryState::Failed:
            return "failed";
    }
    return "sent";
}

ChatService::ChatService(asio::any_io_executor executor, ChatServiceConfig config,
                         ChatEvents events)
    : executor_(std::move(executor)),
      config_(std::move(config)),
      events_(std::move(events)),
      paths_(config_.app_root / "profiles" / config_.profile, config_.profile),
      sessions_(config_.sessions) {
    // The profile name comes from the UI and becomes a directory under
    // profiles/; a separator or ".." in it would put every profile file
    // somewhere else.
    if (!storage::is_valid_profile_name(config_.profile)) {
        throw std::invalid_argument(
            "Invalid profile name. Allowed characters: a-z A-Z 0-9 . _ - (1..64 chars).");
    }
    if (config_.images_in_memory && !events_.on_image_data) {
        throw std::invalid_argument(
            "images_in_memory needs an on_image_data handler to receive the images.");
    }
    crypto::init();
    if (config_.seal_downloads) {
        seal_ = std::make_shared<transfer::SessionSeal>();
    }
    if (config_.downloads_dir.empty()) {
        config_.downloads_dir = paths_.data_dir() / "downloads";
    }
    if (config_.images_dir.empty()) {
        config_.images_dir = paths_.data_dir() / "images";
    }

    session::SessionManager::Callbacks callbacks;
    callbacks.on_transport_state = [this](session::TransportState from,
                                         session::TransportState to,
                                         const std::string& reason) {
        if (to == session::TransportState::Ready && from != session::TransportState::Ready) {
            on_transport_ready(reason);
        }
        if (events_.on_transport_state) {
            events_.on_transport_state(to, reason);
        }
    };
    callbacks.on_peer_state = [this](const std::string& peer_id, session::PeerState,
                                     session::PeerState to, const std::string& reason) {
        if (events_.on_peer_state) {
            events_.on_peer_state(peer_id, to, reason);
        }
    };
    sessions_ = session::SessionManager(config_.sessions, std::move(callbacks));
}

ChatService::~ChatService() {
    if (seal_) {
        seal_->wipe();
    }
}

asio::awaitable<void> ChatService::start() {
    if (running_) {
        co_return;
    }
    std::filesystem::create_directories(paths_.data_dir());
    std::filesystem::create_directories(config_.downloads_dir);
    std::filesystem::create_directories(config_.images_dir);

    emit_system("Initializing Profile: " + config_.profile);
    if (config_.profile == kTransientProfile) {
        emit_notice("profile.transient", "user", {},
                    "Security note: TRANSIENT profile does not persist TOFU trust pins between restarts.");
        emit_system("Use a named profile for persistent peer-key trust continuity.");
    }
    const bool had_destination = load_destination(paths_, config_.profile_password).has_value();
    const bool had_keyring =
        storage::keyring::get(storage::kKeyringService, config_.profile).has_value();
    if (had_keyring) {
        emit_system("Loaded identity from secure keyring");
    } else if (had_destination) {
        emit_system("Loaded identity from encrypted " + paths_.identity_dat().string());
    } else {
        emit_system("Generating new Ed25519 identity...");
    }

    if (config_.profile != kTransientProfile) {
        trust_ = session::TrustStore(paths_.trust_store());
        trust_.load();
        if (trust_.degraded()) {
            emit_error(
                "Trust store could not be read; the damaged file was kept as "
                "*.trust.json.corrupt-*. Every peer will ask for confirmation again.");
        }
    }
    if (events_.on_trust_prompt) {
        trust_.set_prompt_handler(events_.on_trust_prompt);
    }

    sessions_.set_transport_state(session::TransportState::Starting, "start");

    const Bytes signing_seed = load_or_create_signing_seed(paths_);
    if (const std::optional<sam::Destination> existing =
            load_destination(paths_, config_.profile_password)) {
        identity_ = identity_from(config_.profile, *existing, ByteView(signing_seed));
        contacts_ = storage::load_contact_book(paths_.contacts(),
                                              ByteView(identity_.identity_key));
        if (events_.on_local_address) {
            events_.on_local_address(identity_.local_addr);
        }
        if (events_.on_contacts_changed) {
            events_.on_contacts_changed();
        }
    }

    if (!had_destination && !had_keyring && config_.profile != kTransientProfile) {
        emit_system("Identity will be saved encrypted to " + paths_.identity_dat().string());
    }

    emit_notice("session.starting", "user", {}, "Starting I2P session, please wait…");
    sam_ = std::make_shared<sam::SamSession>(executor_, config_.sam);
    sam::SessionOptions options;
    options.session_id = session_nickname(config_.profile);
    options.options = config_.sam_options;
    try {
        if (identity_.destination_base64.empty()) {
            identity_ = co_await load_identity(*sam_, paths_, config_.profile_password);
            contacts_ = storage::load_contact_book(paths_.contacts(),
                                                  ByteView(identity_.identity_key));
            if (events_.on_local_address) {
                events_.on_local_address(identity_.local_addr);
            }
            if (events_.on_contacts_changed) {
                events_.on_contacts_changed();
            }
        }
        options.destination = identity_.destination_base64;
        co_await sam_->open(options);
    } catch (const std::exception& error) {
        sessions_.set_transport_state(session::TransportState::Failed, error.what());
        emit_error("Cannot reach I2P SAM at " + config_.sam.host + ":" +
                   std::to_string(config_.sam.port) +
                   ". Start i2pd or choose a router.");
        running_ = true;
        stopping_ = false;
        co_return;
    }

    sessions_.set_transport_state(session::TransportState::SamConnected,
                                  "sam-session-created");
    sam_session_options_ = options;
    running_ = true;
    stopping_ = false;

    if (config_.blindbox_enabled) {
        const bool replicas_from_config = config_.replicas.has_value();
        if (!replicas_from_config) {
            config_.replicas = storage::load_replica_settings(
                paths_.blindbox_replicas(), ByteView(identity_.identity_key));
        }
        replica_settings_ = *config_.replicas;
        replica_source_ = replicas_from_config ? "config" : "profile-file";
        if (replica_settings_.endpoints.empty() && !replicas_from_config &&
            config_.profile != kTransientProfile &&
            !storage::builtin_release_replicas_disabled()) {
            replica_settings_.endpoints = storage::default_release_blindbox_endpoints();
            config_.replicas = replica_settings_;
            replica_source_ = "release-builtin";
        } else if (replica_settings_.endpoints.empty()) {
            replica_source_ = "none";
        } else if (!replicas_from_config &&
                   storage::same_as_release_builtin_endpoints(replica_settings_.endpoints)) {
            replica_source_ = "release-builtin";
        }
        if (replica_settings_.auth_locked) {
            emit_error(
                "BlindBox replica tokens could not be decrypted; the offline path "
                "will be attempted without them.");
        }
    }

    if (events_.on_local_address) {
        events_.on_local_address(identity_.local_addr);
    }
    emit_notice("tunnels.building", "user", {}, "Building I2P tunnels (may take 1–2 min)...");
    sessions_.set_transport_state(session::TransportState::WarmingTunnels, "tunnel-warmup");

    asio::co_spawn(executor_, [this] { return accept_loop(); }, asio::detached);
    if (config_.blindbox_enabled) {
        asio::co_spawn(executor_, [this] { return blindbox_loop(); }, asio::detached);
    }

    bool tunnels_ready = false;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(90);
    warmup_timer_ = std::make_unique<asio::steady_timer>(executor_);
    while (!stopping_ && std::chrono::steady_clock::now() < deadline) {
        // Hold a local ref: stop() may reset sam_ while this coroutine is still
        // running, and a bare member dereference would then segfault.
        const std::shared_ptr<sam::SamSession> sam = sam_;
        if (!sam) {
            break;
        }
        try {
            (void)co_await sam->naming_lookup(identity_.local_addr + ".b32.i2p");
            tunnels_ready = true;
            break;
        } catch (const std::exception&) {
        }
        if (stopping_ || !warmup_timer_) {
            break;
        }
        warmup_timer_->expires_after(std::chrono::seconds(3));
        boost::system::error_code wait_error;
        co_await warmup_timer_->async_wait(
            asio::redirect_error(asio::use_awaitable, wait_error));
    }
    warmup_timer_.reset();
    if (stopping_) {
        co_return;
    }
    emit_notice("session.online", "user", identity_.local_addr,
                "Online! My Address: " + identity_.local_addr);
    if (tunnels_ready) {
        emit_notice("tunnels.ready", "user", {}, "Tunnels ready. Waiting for incoming connections...");
        sessions_.set_transport_state(session::TransportState::Ready, "tunnels-ready");
    } else {
        emit_notice("tunnels.slow", "user", {},
                    "Tunnels may still be building. Wait 1–2 min before connecting.");
        sessions_.set_transport_state(session::TransportState::Degraded, "tunnels-pending");
    }
    asio::co_spawn(executor_, [this] { return sam_health_loop(); }, asio::detached);
}

asio::awaitable<void> ChatService::stop() {
    if (!running_) {
        co_return;
    }
    stopping_ = true;
    running_ = false;
    if (warmup_timer_) {
        warmup_timer_->cancel();
    }
    sessions_.set_transport_state(session::TransportState::ShuttingDown, "stop");

    for (auto& [addr, peer] : peers_) {
        if (peer->auto_reconnect) {
            peer->auto_reconnect->cancel();
        }
        if (peer->link && !peer->link->closed()) {
            peer->link->close_gracefully();
        }
    }
    peers_.clear();
    // A previous build left secretstream state next to sealed downloads.
    // Remove those sidecars before the master key is wiped.
    remove_seal_sidecars(config_.downloads_dir);
    remove_seal_sidecars(config_.images_dir);
    if (seal_) {
        seal_->wipe();
    }

    for (const auto& [addr, snapshot] : blindbox_snapshots_) {
        save_blindbox_snapshot(addr);
    }
    save_contacts();
    if (trust_.persistent()) {
        trust_.save();
    }
    if (sam_) {
        sam_->close();
        sam_.reset();
    }
    replicas_.reset();
    sessions_.reset();
    sessions_.set_transport_state(session::TransportState::Stopped, "stopped");
    co_return;
}

ChatService::Peer& ChatService::ensure_peer(const std::string& peer_addr) {
    auto found = peers_.find(peer_addr);
    if (found == peers_.end()) {
        auto peer = std::make_unique<Peer>();
        peer->addr = peer_addr;
        found = peers_.emplace(peer_addr, std::move(peer)).first;
    }
    return *found->second;
}

ChatService::Peer* ChatService::find_peer(std::string_view peer_addr) {
    const auto found = peers_.find(std::string(peer_addr));
    return found == peers_.end() ? nullptr : found->second.get();
}

std::uint64_t ChatService::last_outbound_file_msg_id(std::string_view peer) const {
    const auto found = peers_.find(std::string(peer));
    if (found == peers_.end() || found->second == nullptr) {
        return 0;
    }
    return found->second->last_file_offer_msg_id;
}

PeerLinkConfig ChatService::link_config(const std::string& peer_addr,
                                        session::ConnectionDirection direction) {
    PeerLinkConfig config;
    config.session.local_dest_base64 = identity_.public_destination_base64;
    config.session.direction = direction;
    config.session.padding = config_.padding;
    config.session.handshake.local_addr = identity_.local_addr;
    config.session.handshake.peer_addr = peer_addr;
    config.session.handshake.signing_seed = identity_.signing_seed;
    config.session.handshake.signing_public = identity_.signing_public;
    config.session.handshake.trust_verifier = [this](const std::string& addr,
                                                     ByteView signing_key) {
        // A saved contact is an address the user typed, not a key they have
        // seen; its first key still goes through the prompt, as the reference
        // implementation does. Silent pinning is a deliberate opt-in only.
        return trust_.verify_or_pin(addr, signing_key,
                                    config_.trust_auto_accept_first_sighting);
    };
    return config;
}

void ChatService::wire_transfers(Peer& peer) {
    transfer::IncomingTransfers::Config config;
    config.downloads_dir = config_.downloads_dir;
    config.images_dir = config_.images_dir;
    config.images_in_memory = config_.images_in_memory;
    config.seal = seal_;

    const std::string addr = peer.addr;
    transfer::IncomingTransfers::Callbacks callbacks;
    callbacks.send = [this, addr](const transfer::Frame& frame) {
        if (Peer* target = find_peer(addr); target != nullptr && target->link) {
            target->link->send_text(frame.type, frame.body, next_msg_id());
        }
    };
    callbacks.accept_file = [this, addr](const std::string& name, std::uint64_t size) {
        // Avatar pushes are silent metadata: auto-accept, no offer UI.
        const std::filesystem::path offered(name);
        const std::string base = offered.filename().string();
        if (base == ".i2pchat-avatar.jpg" || base.rfind(".i2pchat-avatar.", 0) == 0) {
            return transfer::OfferDecision::Accept;
        }
        if (events_.offer_file) {
            return events_.offer_file(addr, name, size);
        }
        if (events_.accept_file) {
            return events_.accept_file(addr, name, size) ? transfer::OfferDecision::Accept
                                                         : transfer::OfferDecision::Reject;
        }
        return transfer::OfferDecision::Accept;
    };
    callbacks.on_progress = [this, addr](const transfer::Progress& progress) {
        // Chat-history start marker for an incoming file (not avatar/image).
        // Final `[file]` is written only in on_file_received when the transfer completes.
        if (progress.direction == transfer::Direction::Incoming &&
            progress.outcome == transfer::Outcome::Active && progress.transferred == 0 &&
            !progress.inline_image) {
            const std::string& name = progress.name;
            const bool avatar =
                name == ".i2pchat-avatar.jpg" || name.rfind(".i2pchat-avatar.", 0) == 0;
            if (!avatar) {
                storage::HistoryEntry entry;
                entry.kind = "system";
                entry.text = "Receiving file: " + name + " (" + std::to_string(progress.size) +
                             " bytes)";
                entry.ts = storage::now_iso8601_utc();
                append_history(addr, entry);
            }
        }
        if (events_.on_transfer) {
            events_.on_transfer(addr, progress);
        }
    };
    callbacks.on_system = [this](const std::string& message) { emit_system(message); };
    callbacks.on_error = [this](const std::string& message) { emit_error(message); };
    callbacks.on_file_received = [this, addr](const std::filesystem::path& path) {
        const std::string base = path.filename().string();
        const bool avatar =
            base == ".i2pchat-avatar.jpg" || base.rfind(".i2pchat-avatar.", 0) == 0;
        if (!avatar) {
            storage::HistoryEntry entry;
            entry.kind = "in";
            entry.text = "[file] " + path.string();
            entry.ts = storage::now_iso8601_utc();
            append_history(addr, entry);
        }
        if (events_.on_file_received) {
            events_.on_file_received(addr, path);
        }
    };
    callbacks.on_sealed_file = [this, addr](const std::string& id, const std::string& display_name,
                                            const std::filesystem::path& path) {
        if (events_.on_sealed_file) {
            events_.on_sealed_file(addr, id, display_name, path);
        }
        storage::HistoryEntry entry;
        entry.kind = "in";
        // The id is not a path. The display name is what the chat shows after
        // the key is gone and the ciphertext can no longer be opened.
        entry.text = "[file] " + id + " " + display_name;
        entry.ts = storage::now_iso8601_utc();
        append_history(addr, entry);
    };
    callbacks.on_image_received = [this, addr](const std::filesystem::path& path) {
        storage::HistoryEntry entry;
        entry.kind = "in";
        entry.text = "[image] " + path.string();
        entry.ts = storage::now_iso8601_utc();
        append_history(addr, entry);
        if (events_.on_image_received) {
            events_.on_image_received(addr, path);
        }
    };
    callbacks.on_image_data = [this, addr](const std::string& name, const Bytes& data) {
        // Bytes first: the history event is what makes a UI look them up.
        if (events_.on_image_data) {
            events_.on_image_data(addr, name, data);
        }
        storage::HistoryEntry entry;
        entry.kind = "in";
        // No directory: the image was never a file on this device.
        entry.text = "[image] " + name;
        entry.ts = storage::now_iso8601_utc();
        append_history(addr, entry);
    };
    callbacks.on_image_lines_received = [this, addr](const std::string& text) {
        if (events_.on_image_text) {
            events_.on_image_text(addr, text);
        }
    };
    peer.incoming =
        std::make_unique<transfer::IncomingTransfers>(std::move(config), std::move(callbacks));
}

void ChatService::attach_link(Peer& peer, std::shared_ptr<PeerLink> link) {
    // Outbound connect attaches the link before the handshake finishes; when
    // on_established runs it must not close and reattach the same stream.
    if (peer.link == link) {
        return;
    }
    // Two sides dialling at once leaves two streams; the newer one wins, which
    // matches the reference implementation and avoids a split channel.
    if (peer.link && !peer.link->closed()) {
        peer.link->close("replaced by a newer stream");
    }
    peer.link = std::move(link);
    wire_transfers(peer);
}

asio::awaitable<void> ChatService::reconnect_sam_control() {
    if (sam_reconnect_inflight_ || !sam_session_options_ || stopping_) {
        co_return;
    }
    sam_reconnect_inflight_ = true;
    struct ResetInflight {
        ChatService* self;
        ~ResetInflight() { self->sam_reconnect_inflight_ = false; }
    } reset{this};

    emit_notice("router.reconnecting", "user", {}, "Router is back. Reopening the SAM session…");
    sessions_.set_transport_state(session::TransportState::WarmingTunnels, "sam-reconnect");
    if (sam_) {
        sam_->close();
    }
    sam_ = std::make_shared<sam::SamSession>(executor_, config_.sam);
    try {
        co_await sam_->open(*sam_session_options_);
    } catch (const std::exception& error) {
        sessions_.set_transport_state(session::TransportState::Failed, error.what());
        co_return;
    }
    sessions_.set_transport_state(session::TransportState::SamConnected, "sam-reconnected");

    bool tunnels_ready = false;
    try {
        (void)co_await sam_->naming_lookup(identity_.local_addr + ".b32.i2p");
        tunnels_ready = true;
    } catch (const std::exception&) {
    }
    sessions_.set_transport_state(tunnels_ready ? session::TransportState::Ready
                                                : session::TransportState::Degraded,
                                  tunnels_ready ? "tunnels-ready" : "tunnels-pending");
}

asio::awaitable<void> ChatService::sam_health_loop() {
    while (running_ && !stopping_) {
        asio::steady_timer wait(executor_);
        wait.expires_after(std::chrono::seconds(5));
        boost::system::error_code ignored;
        co_await wait.async_wait(asio::redirect_error(asio::use_awaitable, ignored));
        if (!running_ || stopping_) {
            break;
        }

        const bool endpoint_up = co_await sam::probe_sam(
            executor_, config_.sam, std::chrono::seconds(3));
        const std::shared_ptr<sam::SamSession> sam = sam_;
        const auto transport = sessions_.transport_state();

        if (!endpoint_up) {
            if (sam && sam->is_open()) {
                sam->close();
            }
            if (transport != session::TransportState::Failed &&
                transport != session::TransportState::Stopped) {
                sessions_.set_transport_state(session::TransportState::Failed,
                                              "sam-endpoint-unreachable");
            }
            continue;
        }

        if (!sam || !sam->is_open()) {
            co_await reconnect_sam_control();
            continue;
        }

        try {
            (void)co_await sam->naming_lookup(identity_.local_addr + ".b32.i2p");
            if (transport == session::TransportState::Failed ||
                transport == session::TransportState::Degraded ||
                transport == session::TransportState::SamConnected ||
                transport == session::TransportState::WarmingTunnels) {
                sessions_.set_transport_state(session::TransportState::Ready, "tunnel-health-ok");
            }
        } catch (const std::exception& error) {
            const std::string what = error.what();
            if (sam_transport_lost(what)) {
                sam->close();
                sessions_.set_transport_state(session::TransportState::Failed, what);
                continue;
            }
            if (transport == session::TransportState::Ready) {
                sessions_.set_transport_state(session::TransportState::Degraded,
                                              "tunnel-health-timeout");
            }
        }
    }
}

asio::awaitable<void> ChatService::accept_loop() {
    bool reported_router_loss = false;
    while (running_) {
        const std::shared_ptr<sam::SamSession> sam = sam_;
        if (!sam) {
            co_return;
        }
        sam::SamStream stream{asio::ip::tcp::socket(executor_), {}, {}};
        bool accepted = false;
        try {
            stream = co_await sam->accept_stream();
            accepted = true;
        } catch (const std::exception& error) {
            if (running_) {
                const std::string what = error.what();
                if (sam_transport_lost(what)) {
                    // The router socket is gone. Status must leave "ok"; repeating
                    // the same line every two seconds only floods Events.
                    sessions_.set_transport_state(session::TransportState::Failed, what);
                    if (!reported_router_loss) {
                        reported_router_loss = true;
                        emit_error(std::string("I2P router connection lost: ") + what);
                    }
                } else {
                    emit_error(std::string("accepting a peer failed: ") + what);
                }
            }
        }
        if (accepted && reported_router_loss) {
            reported_router_loss = false;
            sessions_.set_transport_state(session::TransportState::SamConnected, "router-back");
        }
        if (!accepted) {
            if (!running_) {
                co_return;
            }
            // A failed ACCEPT usually means the session is gone; without a
            // pause this would spin.
            asio::steady_timer pause(executor_);
            pause.expires_after(std::chrono::seconds(2));
            boost::system::error_code ignored;
            co_await pause.async_wait(asio::redirect_error(asio::use_awaitable, ignored));
            continue;
        }

        // Streams that never finish a handshake must not pile up: each one
        // holds a socket, a coroutine and a slot in the session table.
        if (pending_inbound_.size() >= config_.max_pending_inbound_handshakes) {
            boost::system::error_code ignored;
            stream.socket.shutdown(asio::ip::tcp::socket::shutdown_both, ignored);
            stream.socket.close(ignored);
            continue;
        }

        // An inbound session learns who is calling from the identity preface,
        // and the session layer refuses to be told it in advance, so the link
        // is created anonymously and registered against a peer once the
        // handshake names one. The router, however, does report which
        // destination opened the stream, and I2P guarantees that one: the
        // preface must name the same destination, otherwise a stranger could
        // introduce itself as a contact and have its key pinned under the
        // contact's address.
        std::string sam_peer_addr;
        {
            const std::string& reported = stream.peer_destination;
            const std::string token = reported.substr(0, reported.find(' '));
            try {
                sam_peer_addr = sam::Destination::from_public_base64(token).base32();
            } catch (const std::exception&) {
                sam_peer_addr.clear();
            }
        }
        PeerLinkConfig config = link_config({}, session::ConnectionDirection::Inbound);
        config.handshake_timeout = config_.inbound_handshake_timeout;
        config.session.identity_verifier = [sam_peer_addr](const std::string& claimed,
                                                            const std::string&) {
            return !sam_peer_addr.empty() && claimed == sam_peer_addr;
        };
        PeerLink::Callbacks callbacks;
        callbacks.on_established = [this](PeerLink& link) {
            pending_inbound_.erase(&link);
            on_established(link);
        };
        callbacks.on_frame = [this](PeerLink& link, const PeerFrame& frame) {
            on_frame(link.peer_addr(), frame);
        };
        callbacks.on_closed = [this](PeerLink& link, const std::string& reason) {
            pending_inbound_.erase(&link);
            on_link_closed(link.peer_addr(), reason, link.shared_from_this());
        };

        const std::shared_ptr<PeerLink> link = PeerLink::create(
            std::move(stream.socket), std::move(stream.prebuffered), config,
            std::move(callbacks));
        pending_inbound_.insert(link.get());
        link->start();
    }
}

asio::awaitable<std::string> ChatService::resolve_destination(const std::string& peer) {
    const std::string trimmed = std::string(sam::normalize_peer_address(peer));
    if (peer.size() >= kMinDestinationLength) {
        co_return peer;
    }
    if (trimmed.empty()) {
        throw std::invalid_argument("not an I2P address: " + peer);
    }
    co_return co_await sam_->naming_lookup(trimmed + ".b32.i2p");
}

asio::awaitable<bool> ChatService::connect_peer(std::string peer, bool user_initiated) {
    if (!running_) {
        emit_error("Not connected to a router yet.");
        co_return false;
    }

    std::string destination;
    try {
        destination = co_await resolve_destination(peer);
    } catch (const std::exception& error) {
        emit_error(std::string("could not resolve ") + peer + ": " + error.what());
        co_return false;
    }
    const std::string peer_addr =
        sam::Destination::from_public_base64(destination).base32();
    if (peer_addr == identity_.local_addr) {
        emit_error("That is this client's own address.");
        co_return false;
    }

    Peer& peer_entry = ensure_peer(peer_addr);
    if (user_initiated) {
        peer_entry.user_disconnected = false;
    } else if (peer_entry.user_disconnected) {
        // Disconnect while auto-reconnect / send-path dial was already running.
        co_return false;
    }
    if (live_link(peer_entry.link.get(), sessions_, peer_addr)) {
        co_return true;
    }

    // The handshake timer does not exist yet while SAM is still building the
    // stream. Cover that whole stretch so a send during the dial joins it.
    // This must run before the dead-link reset below, which would otherwise
    // drop a handshake that is still in progress.
    if (peer_entry.connect_inflight) {
        auto gate = std::make_shared<asio::steady_timer>(executor_);
        const auto deadline =
            std::chrono::steady_clock::now() + std::chrono::seconds(150);
        while (std::chrono::steady_clock::now() < deadline) {
            gate->expires_after(std::chrono::milliseconds(200));
            boost::system::error_code ignored;
            co_await gate->async_wait(asio::redirect_error(asio::use_awaitable, ignored));
            Peer* pending = find_peer(peer_addr);
            if (pending == nullptr || pending->user_disconnected) {
                co_return false;
            }
            if (!pending->connect_inflight) {
                co_return live_link(pending->link.get(), sessions_, peer_addr) ||
                         pending->connect_succeeded;
            }
        }
        co_return false;
    }

    if (peer_entry.link != nullptr &&
        (!peer_entry.link->secure() || peer_entry.link->closed() ||
         !sessions_.live_ready(peer_addr))) {
        peer_entry.link.reset();
    }

    if (peer_entry.connect_waiter && peer_entry.link && !peer_entry.link->closed() &&
        !peer_entry.link->secure()) {
        boost::system::error_code ignored;
        co_await peer_entry.connect_waiter->async_wait(
            asio::redirect_error(asio::use_awaitable, ignored));
        Peer* pending = find_peer(peer_addr);
        if (pending == nullptr || pending->user_disconnected) {
            co_return false;
        }
        if (live_link(pending->link.get(), sessions_, peer_addr)) {
            co_return true;
        }
        if (pending->connect_succeeded) {
            co_return true;
        }
        co_return false;
    }

    peer_entry.connect_inflight = true;
    struct ClearInflight {
        Peer& peer;
        ~ClearInflight() { peer.connect_inflight = false; }
    } clear_inflight{peer_entry};

    // Tie-break for simultaneous dials is handled in on_established (prefer inbound).
    // Do not wait here — that delayed the first message by up to 15s when the peer
    // was not dialling us.
    emit_notice("peer.connecting", "peer_state", peer_addr,
                "Connecting to " + peer_addr.substr(0, 16) +
                    "… (first contact may take 30–90s while I2P builds tunnels)");
    sessions_.on_connecting(peer_addr);
    sam::SamStream stream{asio::ip::tcp::socket(executor_), {}, {}};
    try {
        stream = co_await sam_->connect_stream(destination);
    } catch (const std::exception& error) {
        if (Peer* aborted = find_peer(peer_addr);
            aborted != nullptr && aborted->user_disconnected) {
            co_return false;
        }
        const std::string what = error.what();
        const bool router_lost = sam_transport_lost(what);
        const session::TransportState before = sessions_.transport_state();
        if (router_lost) {
            sessions_.set_transport_state(session::TransportState::Failed, what);
        }
        const double delay = sessions_.schedule_reconnect(peer_addr, what);
        sessions_.mark_live_failure(peer_addr, what);
        // One Events line when the router dies; later retries stay quiet.
        if (!router_lost || before != session::TransportState::Failed) {
            emit_error(std::string("connecting to ") + peer_addr.substr(0, 16) + "… failed: " +
                       what + " (retry in " + std::to_string(static_cast<int>(delay)) + "s)");
        }
        co_return false;
    }

    if (peer_entry.user_disconnected) {
        // Hang-up arrived while SAM was still building the outbound stream.
        co_return false;
    }

    peer_entry.connect_succeeded = false;
    peer_entry.connect_waiter = std::make_shared<asio::steady_timer>(executor_);
    peer_entry.connect_waiter->expires_after(kHandshakeTimeout + std::chrono::seconds(5));

    PeerLinkConfig config = link_config(peer_addr, session::ConnectionDirection::Outbound);
    PeerLink::Callbacks callbacks;
    callbacks.on_established = [this](PeerLink& link) { on_established(link); };
    callbacks.on_frame = [this](PeerLink& link, const PeerFrame& frame) {
        on_frame(link.peer_addr(), frame);
    };
    callbacks.on_closed = [this](PeerLink& link, const std::string& reason) {
        on_link_closed(link.peer_addr(), reason, link.shared_from_this());
    };

    auto link = PeerLink::create(std::move(stream.socket), std::move(stream.prebuffered),
                                config, std::move(callbacks));
    attach_link(peer_entry, link);
    sessions_.on_stream_open(peer_addr, destination);
    sessions_.on_handshaking(peer_addr);
    link->start();

    if (peer_entry.user_disconnected) {
        link->close("user disconnect");
        co_return false;
    }

    boost::system::error_code ignored;
    co_await peer_entry.connect_waiter->async_wait(
        asio::redirect_error(asio::use_awaitable, ignored));

    Peer* settled = find_peer(peer_addr);
    if (settled == nullptr || settled->user_disconnected || !settled->connect_succeeded) {
        sessions_.mark_live_failure(peer_addr, settled != nullptr && settled->user_disconnected
                                                   ? "user disconnect"
                                                   : "handshake did not complete");
        if (settled != nullptr && settled->link != nullptr &&
            (settled->user_disconnected || !settled->link->secure())) {
            settled->link->close(settled->user_disconnected ? "user disconnect"
                                                            : "handshake failed");
        }
        co_return false;
    }
    settled->connect_waiter.reset();
    co_return true;
}

void ChatService::set_profile_password(std::string password) {
    if (identity_.destination_base64.empty() || config_.profile == kTransientProfile) {
        throw std::runtime_error("The profile is not open");
    }
    config_.profile_password = std::move(password);
    storage::write_encrypted_profile_dat(paths_.identity_dat(), identity_.destination_base64,
                                         config_.profile, paths_.data_dir(),
                                         config_.profile_password);
}

void ChatService::disconnect_peer(std::string_view peer) {
    const std::string addr = std::string(sam::normalize_peer_address(peer));
    if (addr.empty()) {
        return;
    }
    Peer* entry = find_peer(addr);
    if (entry == nullptr) {
        // Dial may still be resolving; stash the hang-up on a placeholder peer
        // so connect_peer / on_established see it when the address lands.
        entry = &ensure_peer(addr);
    }
    entry->user_disconnected = true;
    entry->had_secure = false;
    entry->auto_attempt = 0;
    entry->auto_reconnect_inflight = false;
    if (entry->auto_reconnect) {
        entry->auto_reconnect->cancel();
        entry->auto_reconnect.reset();
    }
    // Wake a connect_peer that is blocked on the handshake timer.
    if (entry->connect_waiter) {
        entry->connect_waiter->cancel();
    }
    if (entry->link) {
        entry->link->close_gracefully();
    }
    sessions_.on_disconnected(addr, "user-disconnect");
}

void ChatService::on_transport_ready(const std::string& reason) {
    if (stopping_) {
        return;
    }
    (void)reason;
    for (const std::string& peer_id : sessions_.peer_ids()) {
        const session::PeerTransport* pt = sessions_.find_peer(peer_id);
        if (pt == nullptr) {
            continue;
        }
        if (pt->state != session::PeerState::Connecting &&
            pt->state != session::PeerState::Handshaking) {
            continue;
        }
        if (Peer* peer = find_peer(peer_id);
            peer != nullptr && live_link(peer->link.get(), sessions_, peer_id)) {
            continue;
        }
        if (Peer* peer = find_peer(peer_id); peer != nullptr) {
            if (peer->connect_waiter) {
                peer->connect_waiter->cancel();
            }
            peer->connect_inflight = false;
            peer->auto_reconnect_inflight = false;
            if (peer->auto_reconnect) {
                peer->auto_reconnect->cancel();
                peer->auto_reconnect.reset();
            }
        }
        sessions_.on_disconnected(peer_id, "transport-recovered", true);
    }
    for (auto& [addr, peer_ptr] : peers_) {
        Peer& peer = *peer_ptr;
        (void)addr;
        if (peer.user_disconnected || !peer.had_secure) {
            continue;
        }
        if (live_link(peer.link.get(), sessions_, peer.addr)) {
            peer.auto_attempt = 0;
            continue;
        }
        peer.auto_attempt = 0;
        peer.auto_reconnect_inflight = false;
        if (peer.auto_reconnect) {
            peer.auto_reconnect->cancel();
            peer.auto_reconnect.reset();
        }
        schedule_auto_reconnect(peer, true);
    }
}

void ChatService::schedule_auto_reconnect(Peer& peer, bool immediate) {
    if (stopping_ || !peer.had_secure || peer.user_disconnected || peer.auto_reconnect ||
        peer.auto_reconnect_inflight) {
        return;
    }
    if (live_link(peer.link.get(), sessions_, peer.addr)) {
        peer.auto_attempt = 0;
        return;
    }
    const unsigned next = peer.auto_attempt + 1;
    peer.auto_attempt = next;
    // Desync tear-down: dial on the next tick instead of waiting ~20s.
    const int seconds = immediate ? 0 : auto_reconnect_seconds(next);
    peer.auto_reconnect = std::make_shared<asio::steady_timer>(executor_);
    peer.auto_reconnect->expires_after(std::chrono::seconds(seconds));
    sessions_.on_connecting(peer.addr);
    const std::string addr = peer.addr;
    std::shared_ptr<asio::steady_timer> timer = peer.auto_reconnect;
    timer->async_wait([this, addr, timer](const boost::system::error_code& error) {
        if (error || stopping_) {
            return;
        }
        Peer* current = find_peer(addr);
        if (current == nullptr || current->auto_reconnect != timer || current->user_disconnected ||
            !current->had_secure) {
            return;
        }
        current->auto_reconnect.reset();
        if (live_link(current->link.get(), sessions_, addr)) {
            current->auto_attempt = 0;
            return;
        }
        current->auto_reconnect_inflight = true;
        asio::co_spawn(
            executor_,
            [this, addr]() -> asio::awaitable<void> {
                const bool ok = co_await connect_peer(addr);
                Peer* settled = find_peer(addr);
                if (settled != nullptr) {
                    settled->auto_reconnect_inflight = false;
                    if (ok || live_link(settled->link.get(), sessions_, addr)) {
                        settled->auto_attempt = 0;
                    } else if (!settled->user_disconnected) {
                        schedule_auto_reconnect(*settled);
                    }
                }
                co_return;
            },
            asio::detached);
    });
}

void ChatService::on_established(PeerLink& link) {
    const std::string addr = link.peer_addr();
    if (addr.empty()) {
        return;
    }

    Peer& peer = ensure_peer(addr);
    if (peer.user_disconnected) {
        if (link.direction() == session::ConnectionDirection::Outbound) {
            // Disconnect won the race against a finishing auto-reconnect dial.
            // Outbound only — a later inbound from the peer must still be accepted.
            link.close("user disconnect");
            if (peer.connect_waiter) {
                peer.connect_waiter->cancel();
            }
            peer.connect_succeeded = false;
            sessions_.on_disconnected(addr, "user-disconnect");
            return;
        }
        // Peer dialed us after we hung up: treat it as a fresh session.
        peer.user_disconnected = false;
    }

    sessions_.on_secure(addr);
    sessions_.mark_live_ok(addr);

    const std::shared_ptr<PeerLink> established = link.shared_from_this();
    if (peer.link == established) {
        // Outbound dial already registered this stream in connect_peer().
    } else if (!live_link(peer.link.get(), sessions_, addr)) {
        attach_link(peer, established);
    } else if (established->direction() == session::ConnectionDirection::Inbound &&
               peer.link->direction() == session::ConnectionDirection::Outbound) {
        // Remote sends on our acceptor stream; do not keep a parallel outbound dial.
        attach_link(peer, established);
    } else if (established->direction() == session::ConnectionDirection::Outbound &&
               peer.link->direction() == session::ConnectionDirection::Inbound) {
        established->close("duplicate stream");
    } else {
        attach_link(peer, established);
    }
    peer.connect_succeeded = true;
    peer.had_secure = true;
    peer.user_disconnected = false;
    peer.reconnect_grace_spent = false;
    peer.auto_attempt = 0;
    peer.auto_reconnect_inflight = false;
    if (peer.auto_reconnect) {
        peer.auto_reconnect->cancel();
        peer.auto_reconnect.reset();
    }
    if (peer.connect_waiter) {
        peer.connect_waiter->cancel();
    }
    remember_contact(addr, {});
    emit_notice("peer.secure", "peer_state", addr,
                "Secure channel with " + addr.substr(0, 16) + "… established");
    offer_blindbox_root(addr);
    try_request_incoming_file_resume(addr);
}

void ChatService::offer_blindbox_root(const std::string& peer_addr) {
    if (!config_.blindbox_enabled ||
        !blindbox::initiates_root_exchange(identity_.local_addr, peer_addr)) {
        return;
    }
    Peer* peer = find_peer(peer_addr);
    if (peer == nullptr || peer->link == nullptr || !peer->link->secure()) {
        return;
    }
    blindbox::PeerSnapshot& snapshot = blindbox_snapshot(peer_addr);
    const std::optional<blindbox::PendingRoot> pending =
        blindbox::ensure_pending_root(snapshot, config_.blindbox, unix_now());
    if (!pending.has_value()) {
        return;
    }
    if (pending->created) {
        save_blindbox_snapshot(peer_addr);
    }
    peer->link->send_signal(
        protocol::build_blindbox_root(pending->epoch, ByteView(pending->secret)),
        next_msg_id());
}

void ChatService::on_link_closed(const std::string& peer_addr, const std::string& reason,
                                 std::shared_ptr<PeerLink> link) {
    if (peer_addr.empty()) {
        return;
    }
    if (superseded_stream_close(reason)) {
        // attach_link() or duplicate-stream pruning; session continues on the other stream.
        return;
    }
    sessions_.on_disconnected(peer_addr, reason);
    sessions_.clear_inflight(peer_addr);
    Peer* entry = find_peer(peer_addr);
    if (entry == nullptr) {
        return;
    }
    if (link && entry->link == link) {
        entry->link.reset();
    } else if (!link && entry->link && entry->link->closed()) {
        entry->link.reset();
    }
    if (entry->incoming) {
        entry->incoming->reset();
    }
    if (entry->connect_waiter) {
        entry->connect_waiter->cancel();
    }
    emit_notice("peer.disconnected", "peer_state", peer_addr,
                "Disconnected from " + peer_addr.substr(0, 16) + "…: " + reason);
    if (entry->had_secure && !entry->user_disconnected && !stopping_) {
        const bool desync =
            reason.find("Replay protection") != std::string::npos ||
            reason.find("out of sync") != std::string::npos;
        schedule_auto_reconnect(*entry, /*immediate=*/desync);
    }
    if (events_.on_contacts_changed) {
        events_.on_contacts_changed();
    }
}

void ChatService::on_frame(const std::string& peer_addr, const PeerFrame& frame) {
    if (peer_addr.empty()) {
        return;
    }
    sessions_.touch(peer_addr);

    switch (frame.msg_type) {
        case 'U':
            on_text(peer_addr, frame.text(), frame.msg_id);
            return;
        case 'S':
            on_signal(peer_addr, protocol::parse_signal(frame.text()));
            return;
        case 'F':
        case 'D':
        case 'E':
        case 'G':
        case 'I':
            if (Peer* peer = find_peer(peer_addr); peer != nullptr && peer->incoming) {
                peer->incoming->on_frame(frame.msg_type, frame.text(), frame.msg_id);
            }
            return;
        default:
            return;
    }
}

void ChatService::on_text(const std::string& peer_addr, const std::string& text,
                          std::uint64_t msg_id) {
    if (ingest_group_transport(peer_addr, text)) {
        if (Peer* peer = find_peer(peer_addr); peer != nullptr && peer->link && msg_id != 0) {
            peer->link->send_signal(protocol::build_msg_ack(msg_id), next_msg_id());
        }
        return;
    }
    storage::HistoryEntry entry;
    entry.kind = "in";
    entry.text = text;
    entry.ts = storage::now_iso8601_utc();
    if (msg_id != 0) {
        entry.message_id = std::to_string(msg_id);
    }
    append_history(peer_addr, entry);
    remember_contact(peer_addr, text);

    if (Peer* peer = find_peer(peer_addr); peer != nullptr && peer->link && msg_id != 0) {
        peer->link->send_signal(protocol::build_msg_ack(msg_id), next_msg_id());
    }
}

void ChatService::on_signal(const std::string& peer_addr, const protocol::Signal& signal) {
    if (!signal.well_formed && signal.kind != protocol::SignalKind::Unknown) {
        return;
    }
    Peer* peer = find_peer(peer_addr);
    switch (signal.kind) {
        case protocol::SignalKind::MsgAck:
            (void)sessions_.acknowledge_inflight(peer_addr, signal.message_id);
            update_delivery(peer_addr, signal.message_id, DeliveryState::Delivered, "live",
                            "peer-ack");
            return;
        case protocol::SignalKind::FileAck:
        case protocol::SignalKind::ImgAck:
            (void)sessions_.acknowledge_inflight(peer_addr, signal.message_id);
            if (signal.message_id != 0) {
                update_delivery(peer_addr, signal.message_id, DeliveryState::Delivered, "live",
                                "peer-ack");
            } else if (!signal.name.empty()) {
                // Older peers may omit the id; match the latest outgoing media with that name.
                update_delivery_by_media_name(peer_addr, signal.name, DeliveryState::Delivered,
                                              "live", "peer-ack");
            }
            return;
        case protocol::SignalKind::RejectFile:
            emit_system(peer_addr.substr(0, 16) + "… declined " + signal.name);
            if (peer != nullptr) {
                peer->outgoing_file_cancel = true;
                peer->last_outgoing_resumable = false;
                peer->last_outgoing_file_source.clear();
                peer->last_outgoing_bytes_sent = 0;
            }
            return;
        case protocol::SignalKind::AbortFile:
            if (peer != nullptr && peer->incoming) {
                peer->incoming->on_signal(signal);
            }
            if (peer != nullptr) {
                peer->outgoing_file_cancel = true;
                peer->last_outgoing_resumable = false;
                peer->last_outgoing_file_source.clear();
                peer->last_outgoing_bytes_sent = 0;
            }
            return;
        case protocol::SignalKind::FileProgress: {
            if (peer == nullptr || signal.name.empty()) {
                return;
            }
            peer->outbound_peer_received_name = signal.name;
            peer->outbound_peer_received = signal.byte_offset;
            // A progress report that arrives after the send loop already
            // published "completed" would put the bar back on "Sending file".
            if (!peer->file_send_inflight) {
                return;
            }
            if (events_.on_transfer && !peer->last_outgoing_file_name.empty() &&
                peer->last_outgoing_file_name == signal.name) {
                transfer::Progress progress;
                progress.name = signal.name;
                progress.size = peer->last_outgoing_file_size;
                progress.transferred =
                    peer->last_outgoing_file_size == 0
                        ? signal.byte_offset
                        : std::min(peer->last_outgoing_file_size, signal.byte_offset);
                progress.direction = transfer::Direction::Outgoing;
                progress.outcome = transfer::Outcome::Active;
                events_.on_transfer(peer_addr, progress);
            }
            return;
        }
        case protocol::SignalKind::FileResume: {
            if (peer == nullptr || signal.name.empty()) {
                return;
            }
            const std::filesystem::path source = peer->last_outgoing_file_source;
            const std::uint64_t offset = signal.byte_offset;
            if (!peer->last_outgoing_resumable || source.empty() ||
                peer->last_outgoing_file_name != signal.name || offset == 0 ||
                offset > peer->last_outgoing_bytes_sent ||
                offset >= peer->last_outgoing_file_size) {
                emit_error("Cannot resume file: source no longer available.");
                return;
            }
            std::error_code time_ec;
            std::error_code size_ec;
            const auto mtime = std::filesystem::last_write_time(source, time_ec);
            const auto size_now = std::filesystem::file_size(source, size_ec);
            if (time_ec || size_ec || size_now != peer->last_outgoing_file_size ||
                mtime != peer->last_outgoing_mtime) {
                peer->last_outgoing_resumable = false;
                peer->last_outgoing_file_source.clear();
                emit_error("Cannot resume file: source changed.");
                return;
            }
            asio::co_spawn(
                executor_,
                [this, peer_addr, source = std::move(source), offset]() -> asio::awaitable<void> {
                    (void)co_await send_file_resume(peer_addr, source, offset);
                    co_return;
                },
                asio::detached);
            return;
        }
        case protocol::SignalKind::Quit:
            if (peer != nullptr && peer->link) {
                peer->link->close("peer sent QUIT");
            }
            return;
        case protocol::SignalKind::AvatarRequest:
            if (events_.on_avatar_request) {
                events_.on_avatar_request(peer_addr);
            }
            return;
        case protocol::SignalKind::CallSignal:
            if (events_.on_call_signal) {
                events_.on_call_signal(peer_addr, signal.payload);
            }
            return;
        case protocol::SignalKind::BlindBoxRoot: {
            blindbox::PeerSnapshot& snapshot = blindbox_snapshot(peer_addr);
            if (signal.epoch < snapshot.root_epoch) {
                // An older epoch than the one in use is either a replay or a
                // peer that has not caught up; adopting it would send into a
                // slot the peer is not watching.
                return;
            }
            if (snapshot.root_secret.has_value() && snapshot.root_epoch != signal.epoch) {
                blindbox::PreviousRoot previous;
                previous.epoch = snapshot.root_epoch;
                previous.secret = *snapshot.root_secret;
                previous.expires_at = unix_now() + config_.blindbox.privacy.previous_grace_seconds;
                snapshot.prev_roots.insert(snapshot.prev_roots.begin(), previous);
                snapshot.prev_roots = blindbox::prune_previous_roots(
                    std::move(snapshot.prev_roots),
                    config_.blindbox.privacy.max_previous_roots, unix_now());
            }
            snapshot.root_secret = signal.root_secret;
            snapshot.root_epoch = signal.epoch;
            snapshot.root_created_at = unix_now();
            snapshot.root_send_index_base = snapshot.state.send_index;
            save_blindbox_snapshot(peer_addr);
            if (peer != nullptr && peer->link) {
                peer->link->send_signal(protocol::build_blindbox_root_ack(signal.epoch),
                                        next_msg_id());
            }
            emit_system("Offline delivery enabled with " + peer_addr.substr(0, 16) + "…");
            return;
        }
        case protocol::SignalKind::BlindBoxRootAck: {
            blindbox::PeerSnapshot& snapshot = blindbox_snapshot(peer_addr);
            if (blindbox::commit_pending_root(snapshot, signal.epoch, config_.blindbox,
                                              unix_now())) {
                save_blindbox_snapshot(peer_addr);
                emit_system("Offline delivery enabled with " + peer_addr.substr(0, 16) + "…");
            }
            return;
        }
        default:
            return;
    }
}

asio::awaitable<std::vector<std::uint64_t>> ChatService::send_text(std::string peer,
                                                                   std::string text,
                                                                   bool force_offline) {
    std::vector<std::uint64_t> ids;
    const std::string peer_addr = std::string(sam::normalize_peer_address(peer));
    if (peer_addr.empty()) {
        emit_error("not an I2P address: " + peer);
        co_return ids;
    }

    if (!force_offline) {
        Peer* target = find_peer(peer_addr);
        if (target == nullptr || !live_link(target->link.get(), sessions_, peer_addr)) {
            (void)co_await connect_peer(peer);
        }
    }

    const std::vector<std::string> chunks = protocol::split_long_chat_text(text);
    adopt_peer_history_ids(peer_addr);
    for (const std::string& chunk : chunks) {
        const std::uint64_t msg_id = next_msg_id();
        storage::HistoryEntry entry;
        entry.kind = "out";
        entry.text = chunk;
        entry.ts = storage::now_iso8601_utc();
        entry.message_id = std::to_string(msg_id);

        Peer* target = find_peer(peer_addr);
        bool live_path = !force_offline && target != nullptr &&
                         live_link(target->link.get(), sessions_, peer_addr);
        // A contact that was just secure may be back on the next tunnel. Hold
        // the message for that window instead of dropping it into BlindBox.
        // An explicit offline send, including the quit flush, does not wait.
        if (!force_offline && !live_path && target != nullptr && target->had_secure &&
            !target->user_disconnected && !target->reconnect_grace_spent && !stopping_) {
            emit_system("Waiting for " + peer_addr.substr(0, 16) +
                        "… to reconnect before offline delivery");
            bool nudged = false;
            const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(60);
            while (!stopping_ && std::chrono::steady_clock::now() < deadline) {
                Peer* again = find_peer(peer_addr);
                if (again != nullptr && live_link(again->link.get(), sessions_, peer_addr)) {
                    target = again;
                    live_path = true;
                    break;
                }
                if (!nudged && again != nullptr && again->auto_reconnect &&
                    !again->auto_reconnect_inflight) {
                    again->auto_reconnect->expires_after(std::chrono::seconds(0));
                    nudged = true;
                } else if (again != nullptr) {
                    schedule_auto_reconnect(*again);
                }
                asio::steady_timer breath(executor_);
                breath.expires_after(std::chrono::seconds(1));
                boost::system::error_code ignored;
                co_await breath.async_wait(asio::redirect_error(asio::use_awaitable, ignored));
            }
            if (!live_path && !stopping_) {
                if (Peer* spent = find_peer(peer_addr); spent != nullptr) {
                    spent->reconnect_grace_spent = true;
                }
            }
        }
        // Shutdown cancelled the wait. Do not drop the text into BlindBox on the way out.
        if (stopping_ && !live_path) {
            co_return ids;
        }
        if (live_path) {
            entry.delivery_state = "sent";
            entry.delivery_route = "live";
            append_history(peer_addr, entry);
            target->link->send_text('U', chunk, msg_id);
            sessions_.register_inflight(peer_addr, msg_id);
            if (events_.on_delivery) {
                events_.on_delivery(DeliveryReport{peer_addr, msg_id, DeliveryState::Sent,
                                                   "live", "sent"});
            }
            ids.push_back(msg_id);
            remember_contact(peer_addr, chunk);
            continue;
        }

        entry.delivery_state = "sending";
        entry.delivery_route = "blindbox";
        append_history(peer_addr, entry);
        const bool queued = co_await send_offline(peer_addr, chunk, msg_id);
        if (queued) {
            ids.push_back(msg_id);
            remember_contact(peer_addr, chunk);
        }
    }
    co_return ids;
}

bool ChatService::ensure_replica_client() {
    if (replicas_) {
        return true;
    }
    if (!config_.blindbox_enabled || replica_settings_.endpoints.empty()) {
        return false;
    }
    blindbox::ReplicaClientConfig config;
    config.endpoints = replica_settings_.endpoints;
    config.replica_auth = replica_settings_.auth;
    try {
        blindbox::StreamFactory factory =
            config_.blindbox_over_sam && sam_
                ? blindbox::sam_stream_factory(sam_)
                : blindbox::direct_stream_factory(executor_);
        replicas_ = std::make_shared<blindbox::ReplicaClient>(executor_, std::move(config),
                                                              std::move(factory));
    } catch (const std::exception& error) {
        emit_error(std::string("BlindBox replicas are misconfigured: ") + error.what());
        return false;
    }
    return true;
}

asio::awaitable<bool> ChatService::send_offline(const std::string& peer_addr,
                                               std::string text, std::uint64_t msg_id) {
    if (!ensure_replica_client()) {
        update_delivery(peer_addr, msg_id, DeliveryState::Failed, "blindbox",
                        "no-replicas");
        emit_error("Peer is offline and no BlindBox replicas are configured.");
        co_return false;
    }
    blindbox::PeerSnapshot& snapshot = blindbox_snapshot(peer_addr);
    if (!snapshot.root_secret.has_value()) {
        update_delivery(peer_addr, msg_id, DeliveryState::Failed, "blindbox", "no-root");
        emit_error(
            "Peer is offline and no offline channel has been agreed yet — connect once "
            "while both clients are online.");
        co_return false;
    }

    const Bytes frame =
        protocol::encode_frame('U', as_bytes(text), msg_id, 0);
    try {
        const blindbox::SendOutcome outcome = co_await blindbox::send_pairwise(
            *replicas_, snapshot, identity_.local_addr, frame, config_.blindbox, unix_now());
        save_blindbox_snapshot(peer_addr);
        update_delivery(peer_addr, msg_id, DeliveryState::Queued, "blindbox",
                        "slot " + std::to_string(outcome.index));
        co_return true;
    } catch (const std::exception& error) {
        update_delivery(peer_addr, msg_id, DeliveryState::Failed, "blindbox", error.what());
        emit_error(std::string("BlindBox send failed: ") + error.what() +
                   " — use Connect or wait for the peer to message you once for a live channel.");
        co_return false;
    }
}

asio::awaitable<bool> ChatService::send_file(std::string peer, std::filesystem::path path) {
    const std::string peer_addr = std::string(sam::normalize_peer_address(peer));
    Peer* target = find_peer(peer_addr);
    if (target == nullptr || target->link == nullptr || !target->link->secure()) {
        emit_error("Files can only be sent over a live connection.");
        co_return false;
    }

    // Queue behind another outgoing file/image on this peer.
    while (target->file_send_inflight && !stopping_) {
        asio::steady_timer wait(executor_);
        wait.expires_after(std::chrono::milliseconds(20));
        boost::system::error_code ignored;
        co_await wait.async_wait(asio::redirect_error(asio::use_awaitable, ignored));
        target = find_peer(peer_addr);
        if (target == nullptr || target->link == nullptr || !target->link->secure()) {
            emit_error("Files can only be sent over a live connection.");
            co_return false;
        }
    }
    target->file_send_inflight = true;
    if (target->outgoing_file_cancel) {
        target->outgoing_file_cancel = false;
        target->file_send_inflight = false;
        target->last_outgoing_resumable = false;
        target->last_outgoing_file_source.clear();
        target->last_outgoing_bytes_sent = 0;
        emit_system("File transfer cancelled");
        co_return false;
    }

    std::optional<transfer::OutgoingTransfer> outgoing;
    const std::filesystem::path source = path;
    const std::string source_base = source.filename().string();
    const bool avatar_wire = source_base == ".i2pchat-avatar.jpg" ||
                             source_base.rfind(".i2pchat-avatar.", 0) == 0;
    try {
        outgoing.emplace(std::move(path), false);
    } catch (const std::exception& error) {
        target->file_send_inflight = false;
        emit_error(std::string("cannot send that file: ") + error.what());
        co_return false;
    }
    std::error_code time_ec;
    std::error_code size_ec;
    const auto mtime = std::filesystem::last_write_time(source, time_ec);
    const auto size_now = std::filesystem::file_size(source, size_ec);
    target->last_outgoing_file_source = source;
    target->last_outgoing_file_name = outgoing->name();
    target->last_outgoing_file_size = outgoing->size();
    target->last_outgoing_bytes_sent = 0;
    target->last_outgoing_mtime = mtime;
    target->last_outgoing_resumable = !time_ec && !size_ec && size_now == outgoing->size();
    target->outbound_peer_received = 0;
    target->outbound_peer_received_name.clear();

    adopt_peer_history_ids(peer_addr);
    const std::uint64_t msg_id = next_msg_id();
    target->last_file_offer_msg_id = msg_id;
    if (!avatar_wire) {
        storage::HistoryEntry entry;
        entry.kind = "out";
        entry.text = "[file] " + source.string();
        entry.ts = storage::now_iso8601_utc();
        entry.message_id = std::to_string(msg_id);
        entry.delivery_state = "sent";
        entry.delivery_route = "live";
        append_history(peer_addr, entry);
        sessions_.register_inflight(peer_addr, msg_id);
        if (events_.on_delivery) {
            events_.on_delivery(
                DeliveryReport{peer_addr, msg_id, DeliveryState::Sent, "live", "sent"});
        }
    }

    const transfer::Frame header = outgoing->header();
    target->link->send_text(header.type, header.body, msg_id);
    // A few chunks in the app outbox, then wait until they are accepted by the
    // socket. Text, ACKs and pings are high priority and leave before the next
    // burst, instead of sitting behind the rest of the file inside i2pd.
    constexpr std::size_t kFileOutboxWindow = 4;
    while (!stopping_) {
        Peer* still = find_peer(peer_addr);
        if (still == nullptr || still->link == nullptr || still->link->closed()) {
            if (Peer* done = find_peer(peer_addr); done != nullptr) {
                done->file_send_inflight = false;
            }
            update_delivery(peer_addr, msg_id, DeliveryState::Failed, "live", "connection dropped");
            emit_error("Connection dropped mid-transfer.");
            co_return false;
        }
        if (stop_outgoing_if_cancelled(peer_addr, *outgoing)) {
            update_delivery(peer_addr, msg_id, DeliveryState::Failed, "live", "cancelled");
            co_return false;
        }
        std::optional<transfer::Frame> next = outgoing->next();
        if (!next) {
            break;
        }
        while (!still->link->closed() &&
               still->link->normal_outbox_depth() >= kFileOutboxWindow && !stopping_) {
            asio::steady_timer pause(executor_);
            pause.expires_after(std::chrono::milliseconds(5));
            boost::system::error_code ignored;
            co_await pause.async_wait(asio::redirect_error(asio::use_awaitable, ignored));
            still = find_peer(peer_addr);
            if (still == nullptr || still->link == nullptr || still->link->closed()) {
                if (Peer* done = find_peer(peer_addr); done != nullptr) {
                    done->file_send_inflight = false;
                }
                update_delivery(peer_addr, msg_id, DeliveryState::Failed, "live",
                                "connection dropped");
                emit_error("Connection dropped mid-transfer.");
                co_return false;
            }
            if (stop_outgoing_if_cancelled(peer_addr, *outgoing)) {
                update_delivery(peer_addr, msg_id, DeliveryState::Failed, "live", "cancelled");
                co_return false;
            }
        }
        still->link->send_text(next->type, next->body, next_msg_id());
        still->last_outgoing_bytes_sent = outgoing->sent();
        if (events_.on_transfer) {
            transfer::Progress progress = outgoing->progress();
            progress.size = outgoing->size();
            if (still->outbound_peer_received_name == progress.name &&
                still->outbound_peer_received > 0) {
                progress.transferred =
                    std::min(outgoing->size(), still->outbound_peer_received);
            }
            events_.on_transfer(peer_addr, progress);
        }
        asio::steady_timer breath(executor_);
        breath.expires_after(std::chrono::milliseconds(0));
        boost::system::error_code ignored;
        co_await breath.async_wait(asio::redirect_error(asio::use_awaitable, ignored));
    }
    Peer* tail = find_peer(peer_addr);
    if (tail == nullptr || tail->link == nullptr) {
        update_delivery(peer_addr, msg_id, DeliveryState::Failed, "live", "connection dropped");
        emit_error("Connection dropped mid-transfer.");
        if (Peer* done = find_peer(peer_addr); done != nullptr) {
            done->file_send_inflight = false;
        }
        co_return false;
    }
    const bool flushed = co_await tail->link->wait_outbox_idle();
    if (!flushed || outgoing->sent() != outgoing->size()) {
        update_delivery(peer_addr, msg_id, DeliveryState::Failed, "live", "outbox flush");
        emit_error("Connection dropped mid-transfer.");
        if (Peer* done = find_peer(peer_addr); done != nullptr) {
            done->file_send_inflight = false;
        }
        co_return false;
    }
    if (events_.on_transfer) {
        events_.on_transfer(peer_addr, outgoing->progress(transfer::Outcome::Completed));
    }
    if (Peer* done = find_peer(peer_addr); done != nullptr) {
        done->file_send_inflight = false;
        done->last_outgoing_resumable = false;
        done->last_outgoing_file_source.clear();
        done->last_outgoing_file_name.clear();
        done->last_outgoing_bytes_sent = 0;
    }
    co_return true;
}

void ChatService::try_request_incoming_file_resume(const std::string& peer_addr) {
    Peer* peer = find_peer(peer_addr);
    if (peer == nullptr || peer->link == nullptr || !peer->link->secure() ||
        peer->incoming == nullptr) {
        return;
    }
    const auto request = peer->incoming->file_resume_request();
    if (!request) {
        return;
    }
    if (!peer->incoming->arm_file_receive_for_resume()) {
        emit_error("Cannot reopen the partial file for resume.");
        return;
    }
    peer->link->send_signal(
        protocol::build_file_resume(request->first, request->second), next_msg_id());
    emit_system("Requested file resume for " + request->first + " from " +
                std::to_string(request->second) + " bytes");
}

asio::awaitable<bool> ChatService::send_file_resume(std::string peer, std::filesystem::path path,
                                                    std::uint64_t offset) {
    const std::string peer_addr = std::string(sam::normalize_peer_address(peer));
    Peer* target = find_peer(peer_addr);
    if (target == nullptr || target->link == nullptr || !target->link->secure()) {
        co_return false;
    }
    while (target->file_send_inflight && !stopping_) {
        asio::steady_timer wait(executor_);
        wait.expires_after(std::chrono::milliseconds(20));
        boost::system::error_code ignored;
        co_await wait.async_wait(asio::redirect_error(asio::use_awaitable, ignored));
        target = find_peer(peer_addr);
        if (target == nullptr || target->link == nullptr || !target->link->secure()) {
            co_return false;
        }
    }
    std::error_code time_ec;
    std::error_code size_ec;
    const auto mtime = std::filesystem::last_write_time(path, time_ec);
    const auto size_now = std::filesystem::file_size(path, size_ec);
    if (!target->last_outgoing_resumable || target->last_outgoing_file_source != path ||
        offset == 0 || offset > target->last_outgoing_bytes_sent ||
        offset >= target->last_outgoing_file_size || time_ec || size_ec ||
        size_now != target->last_outgoing_file_size || mtime != target->last_outgoing_mtime) {
        emit_error("Cannot resume file: source no longer available.");
        co_return false;
    }
    target->file_send_inflight = true;
    if (target->outgoing_file_cancel) {
        target->outgoing_file_cancel = false;
        target->file_send_inflight = false;
        target->last_outgoing_resumable = false;
        target->last_outgoing_file_source.clear();
        target->last_outgoing_bytes_sent = 0;
        emit_system("File transfer cancelled");
        co_return false;
    }
    const std::filesystem::path source = path;
    std::optional<transfer::OutgoingTransfer> outgoing;
    try {
        outgoing.emplace(std::move(path), false, 4096, offset);
    } catch (const std::exception& error) {
        target->file_send_inflight = false;
        emit_error(std::string("cannot resume that file: ") + error.what());
        co_return false;
    }
    target->last_outgoing_file_source = source;
    target->last_outgoing_file_name = outgoing->name();
    emit_system("Resuming file " + outgoing->name() + " from " + std::to_string(offset) +
                " bytes");

    constexpr std::size_t kFileOutboxWindow = 4;
    while (!stopping_) {
        Peer* still = find_peer(peer_addr);
        if (still == nullptr || still->link == nullptr || still->link->closed()) {
            if (Peer* done = find_peer(peer_addr); done != nullptr) {
                done->file_send_inflight = false;
            }
            emit_error("Connection dropped mid-transfer.");
            co_return false;
        }
        if (stop_outgoing_if_cancelled(peer_addr, *outgoing)) {
            co_return false;
        }
        std::optional<transfer::Frame> next = outgoing->next();
        if (!next) {
            break;
        }
        while (!still->link->closed() &&
               still->link->normal_outbox_depth() >= kFileOutboxWindow && !stopping_) {
            asio::steady_timer pause(executor_);
            pause.expires_after(std::chrono::milliseconds(5));
            boost::system::error_code ignored;
            co_await pause.async_wait(asio::redirect_error(asio::use_awaitable, ignored));
            still = find_peer(peer_addr);
            if (still == nullptr || still->link == nullptr || still->link->closed()) {
                if (Peer* done = find_peer(peer_addr); done != nullptr) {
                    done->file_send_inflight = false;
                }
                emit_error("Connection dropped mid-transfer.");
                co_return false;
            }
            if (stop_outgoing_if_cancelled(peer_addr, *outgoing)) {
                co_return false;
            }
        }
        still->link->send_text(next->type, next->body, next_msg_id());
        still->last_outgoing_bytes_sent = outgoing->sent();
        if (events_.on_transfer) {
            events_.on_transfer(peer_addr, outgoing->progress());
        }
        asio::steady_timer breath(executor_);
        breath.expires_after(std::chrono::milliseconds(0));
        boost::system::error_code ignored;
        co_await breath.async_wait(asio::redirect_error(asio::use_awaitable, ignored));
    }
    Peer* tail = find_peer(peer_addr);
    if (tail == nullptr || tail->link == nullptr) {
        if (Peer* done = find_peer(peer_addr); done != nullptr) {
            done->file_send_inflight = false;
        }
        co_return false;
    }
    const bool flushed = co_await tail->link->wait_outbox_idle();
    if (!flushed || outgoing->sent() != outgoing->size()) {
        emit_error("Connection dropped mid-transfer.");
        if (Peer* done = find_peer(peer_addr); done != nullptr) {
            done->file_send_inflight = false;
        }
        co_return false;
    }
    if (events_.on_transfer) {
        events_.on_transfer(peer_addr, outgoing->progress(transfer::Outcome::Completed));
    }
    if (Peer* done = find_peer(peer_addr); done != nullptr) {
        done->file_send_inflight = false;
        done->last_outgoing_resumable = false;
        done->last_outgoing_file_source.clear();
        done->last_outgoing_file_name.clear();
        done->last_outgoing_bytes_sent = 0;
    }
    co_return true;
}

asio::awaitable<bool> ChatService::send_image(std::string peer, std::filesystem::path path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        emit_error("cannot send that image: unreadable");
        co_return false;
    }
    const std::string raw((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    const Bytes bytes(raw.begin(), raw.end());
    const Bytes stripped = transfer::strip_image_metadata(ByteView(bytes));
    if (!transfer::detect_inline_image_format(ByteView(stripped))) {
        emit_error("cannot send that image: unsupported format");
        co_return false;
    }
    if (stripped.size() > transfer::kMaxImageSize) {
        emit_error("cannot send that image: too large");
        co_return false;
    }
    const std::string name = transfer::sanitize_filename(path.filename().string());
    const std::filesystem::path dest = config_.images_dir / "out" / name;
    std::error_code mkdir_error;
    std::filesystem::create_directories(dest.parent_path(), mkdir_error);
    std::ofstream out(dest, std::ios::binary | std::ios::trunc);
    out.write(reinterpret_cast<const char*>(stripped.data()),
              static_cast<std::streamsize>(stripped.size()));
    if (!out) {
        emit_error("cannot send that image: cannot stage file");
        co_return false;
    }
    out.close();
    co_return co_await send_file(std::move(peer), dest);
}

bool ChatService::complete_deferred_trust(std::string_view peer, bool accept) {
    const std::string addr = std::string(sam::normalize_peer_address(peer));
    if (addr.empty()) {
        return false;
    }
    for (PeerLink* link : pending_inbound_) {
        if (link != nullptr && link->peer_addr() == addr && link->awaiting_trust()) {
            return link->complete_deferred_trust(accept);
        }
    }
    Peer* entry = find_peer(addr);
    if (entry != nullptr && entry->link != nullptr && entry->link->awaiting_trust()) {
        return entry->link->complete_deferred_trust(accept);
    }
    return false;
}

bool ChatService::send_signal(std::string_view peer, std::string_view signal_payload) {
    const std::string peer_addr = std::string(sam::normalize_peer_address(peer));
    Peer* target = find_peer(peer_addr);
    if (target == nullptr || target->link == nullptr || !target->link->secure() ||
        target->link->closed()) {
        return false;
    }
    if (signal_payload.find("ABORT_FILE") != std::string_view::npos) {
        target->outgoing_file_cancel = true;
        target->last_outgoing_resumable = false;
        target->last_outgoing_file_source.clear();
        target->last_outgoing_bytes_sent = 0;
    }
    target->link->send_signal(signal_payload, next_msg_id());
    return true;
}

bool ChatService::stop_outgoing_if_cancelled(const std::string& peer_addr,
                                            transfer::OutgoingTransfer& outgoing) {
    Peer* peer = find_peer(peer_addr);
    if (peer == nullptr || !peer->outgoing_file_cancel) {
        return false;
    }
    outgoing.cancel();
    peer->outgoing_file_cancel = false;
    peer->file_send_inflight = false;
    peer->last_outgoing_resumable = false;
    peer->last_outgoing_file_source.clear();
    peer->last_outgoing_bytes_sent = 0;
    emit_system("File transfer cancelled");
    return true;
}

bool ChatService::respond_file_offer(std::string_view peer, bool accept) {
    Peer* entry = find_peer(sam::normalize_peer_address(peer));
    if (entry == nullptr || !entry->incoming) {
        return false;
    }
    return entry->incoming->resolve_pending_offer(accept);
}

bool ChatService::unseal_download(const std::filesystem::path& src,
                                  const std::filesystem::path& dest) const {
    if (!seal_ || !seal_->live() || src.empty() || dest.empty() || src == dest) {
        return false;
    }
    std::error_code error;
    if (!path_inside_directory(config_.downloads_dir, src) ||
        !std::filesystem::is_regular_file(src, error)) {
        return false;
    }
    const std::filesystem::path root =
        std::filesystem::weakly_canonical(config_.downloads_dir, error);
    if (error || root.empty()) {
        return false;
    }
    const std::filesystem::path file = std::filesystem::weakly_canonical(src, error);
    if (error) {
        return false;
    }
    // Do not decrypt back into the sealed cache: that would leave plaintext
    // next to the ciphertext under the same ephemeral directory.
    const std::filesystem::path out = std::filesystem::absolute(dest, error);
    if (error) {
        return false;
    }
    const std::string root_text = root.string();
    const std::string prefix = root_text + std::string(1, std::filesystem::path::preferred_separator);
    const std::string out_text = out.lexically_normal().string();
    if (out_text.rfind(prefix, 0) == 0 || out_text.rfind(root_text + "/", 0) == 0) {
        return false;
    }
    return transfer::unseal_file(seal_->key(), file, dest);
}

asio::awaitable<void> ChatService::blindbox_loop() {
    asio::steady_timer timer(executor_);
    while (running_) {
        timer.expires_after(config_.blindbox_poll_interval);
        boost::system::error_code error;
        co_await timer.async_wait(asio::redirect_error(asio::use_awaitable, error));
        if (error || !running_) {
            co_return;
        }
        try {
            co_await poll_blindbox();
        } catch (const std::exception& failure) {
            emit_error(std::string("BlindBox poll failed: ") + failure.what());
        }
    }
}

asio::awaitable<std::size_t> ChatService::poll_blindbox() {
    if (!ensure_replica_client()) {
        co_return 0;
    }
    std::size_t delivered = 0;
    // Snapshot the addresses first: collecting mutates the map.
    std::vector<std::string> addrs;
    for (const auto& [addr, snapshot] : blindbox_snapshots_) {
        if (snapshot.root_secret.has_value() || !snapshot.prev_roots.empty()) {
            addrs.push_back(addr);
        }
    }
    for (const std::string& addr : addrs) {
        delivered += co_await collect_from_peer(addr);
    }
    delivered += co_await collect_from_groups();
    if (config_.blindbox.privacy.cover_gets > 0) {
        co_await blindbox::emit_cover_gets(*replicas_, config_.blindbox.privacy.cover_gets);
    }
    co_return delivered;
}

asio::awaitable<std::size_t> ChatService::collect_from_peer(const std::string& peer_addr) {
    blindbox::PeerSnapshot& snapshot = blindbox_snapshot(peer_addr);
    std::vector<blindbox::ReceivedMessage> messages;
    try {
        messages = co_await blindbox::poll_pairwise(*replicas_, snapshot,
                                                    identity_.local_addr, config_.blindbox,
                                                    unix_now());
    } catch (const std::exception& error) {
        emit_error(std::string("BlindBox collection failed: ") + error.what());
        co_return 0;
    }
    if (messages.empty()) {
        co_return 0;
    }
    save_blindbox_snapshot(peer_addr);

    std::size_t delivered = 0;
    for (const blindbox::ReceivedMessage& message : messages) {
        // A collected blob holds one plaintext vNext frame, the same bytes the
        // live path would have carried.
        protocol::FrameReader reader;
        reader.feed(ByteView(message.frame));
        try {
            while (const std::optional<protocol::Frame> frame = reader.next()) {
                if (frame->msg_type != 'U') {
                    continue;
                }
                const std::string text = to_string(ByteView(frame->payload));
                if (ingest_group_transport(peer_addr, text)) {
                    ++delivered;
                    continue;
                }
                storage::HistoryEntry entry;
                entry.kind = "in";
                entry.text = text;
                entry.ts = storage::now_iso8601_utc();
                entry.delivery_route = "blindbox";
                if (frame->msg_id != 0) {
                    entry.message_id = std::to_string(frame->msg_id);
                }
                append_history(peer_addr, entry);
                remember_contact(peer_addr, entry.text);
                ++delivered;
            }
        } catch (const protocol::ProtocolError& error) {
            emit_error(std::string("a collected BlindBox message was malformed: ") +
                       error.what());
        }
    }
    co_return delivered;
}

asio::awaitable<std::size_t> ChatService::collect_from_groups() {
    if (!ensure_replica_client()) {
        co_return 0;
    }
    std::size_t delivered = 0;
    const std::vector<groups::GroupState> states =
        groups::list_states(paths_, ByteView(identity_.identity_key),
                            ByteView(identity_.signing_seed));
    for (const groups::GroupState& state : states) {
        std::optional<groups::StoredConversation> conv = load_group(state.group_id());
        if (!conv || !conv->blindbox_channel || !conv->blindbox_channel->root_secret) {
            continue;
        }
        for (const std::string& member : conv->state.members()) {
            if (groups::normalize_member_id(member) ==
                groups::normalize_member_id(identity_.local_addr)) {
                continue;
            }
            std::vector<blindbox::ReceivedMessage> messages;
            try {
                messages = co_await blindbox::poll_group(
                    *replicas_, *conv->blindbox_channel, member, config_.blindbox, unix_now());
            } catch (const std::exception& error) {
                emit_error(std::string("Group BlindBox collection failed: ") + error.what());
                continue;
            }
            for (const blindbox::ReceivedMessage& message : messages) {
                protocol::FrameReader reader;
                reader.feed(ByteView(message.frame));
                try {
                    while (const std::optional<protocol::Frame> frame = reader.next()) {
                        if (frame->msg_type != 'U') {
                            continue;
                        }
                        const std::string text = to_string(ByteView(frame->payload));
                        if (ingest_group_transport(member, text)) {
                            ++delivered;
                        }
                    }
                } catch (const protocol::ProtocolError& error) {
                    emit_error(std::string("a collected group BlindBox message was malformed: ") +
                               error.what());
                }
            }
        }
        try {
            groups::save_conversation(paths_, *conv, ByteView(identity_.identity_key),
                                      ByteView(identity_.signing_seed));
        } catch (const std::exception& error) {
            emit_error(std::string("could not save group BlindBox state: ") + error.what());
        }
    }
    co_return delivered;
}

blindbox::PeerSnapshot& ChatService::blindbox_snapshot(const std::string& peer_addr) {
    const auto found = blindbox_snapshots_.find(peer_addr);
    if (found != blindbox_snapshots_.end()) {
        return found->second;
    }
    const std::filesystem::path path =
        paths_.data_dir() /
        blindbox::peer_state_filename(config_.profile, peer_addr);
    blindbox::PeerSnapshot snapshot = blindbox::load_peer_snapshot(
        path, peer_addr, config_.profile, ByteView(identity_.signing_seed));
    return blindbox_snapshots_.emplace(peer_addr, std::move(snapshot)).first->second;
}

void ChatService::save_blindbox_snapshot(const std::string& peer_addr) {
    const auto found = blindbox_snapshots_.find(peer_addr);
    if (found == blindbox_snapshots_.end() || config_.profile == kTransientProfile) {
        return;
    }
    const std::filesystem::path path =
        paths_.data_dir() / blindbox::peer_state_filename(config_.profile, peer_addr);
    try {
        blindbox::save_peer_snapshot(path, found->second, config_.profile,
                                     ByteView(identity_.signing_seed));
    } catch (const std::exception& error) {
        emit_error(std::string("could not save BlindBox state: ") + error.what());
    }
}

void ChatService::append_history(const std::string& peer_addr, storage::HistoryEntry entry) {
    std::vector<storage::HistoryEntry>& entries = history_[peer_addr];
    if (entries.empty()) {
        entries = storage::load_history(paths_, peer_addr, ByteView(identity_.identity_key));
    }
    entries.push_back(entry);
    if (config_.profile != kTransientProfile) {
        try {
            storage::save_history(paths_, peer_addr, entries,
                                  ByteView(identity_.identity_key), retention_for(peer_addr));
        } catch (const std::exception& error) {
            emit_error(std::string("could not save history: ") + error.what());
        }
    }
    if (events_.on_history) {
        events_.on_history(peer_addr, entry);
    }
}

void ChatService::update_delivery(const std::string& peer_addr, std::uint64_t msg_id,
                                  DeliveryState state, const std::string& route,
                                  const std::string& reason) {
    const std::string id = std::to_string(msg_id);
    std::vector<storage::HistoryEntry>& entries = history_[peer_addr];
    if (entries.empty()) {
        entries = storage::load_history(paths_, peer_addr, ByteView(identity_.identity_key));
    }
    for (auto entry = entries.rbegin(); entry != entries.rend(); ++entry) {
        if (entry->message_id.has_value() && *entry->message_id == id) {
            entry->delivery_state = std::string(delivery_state_name(state));
            entry->delivery_route = route;
            entry->delivery_reason = reason;
            break;
        }
    }
    if (config_.profile != kTransientProfile && !entries.empty()) {
        try {
            storage::save_history(paths_, peer_addr, entries,
                                  ByteView(identity_.identity_key), retention_for(peer_addr));
        } catch (const std::exception&) {
            // A delivery marker is not worth failing a send over.
        }
    }
    if (events_.on_delivery) {
        events_.on_delivery(DeliveryReport{peer_addr, msg_id, state, route, reason});
    }
}

void ChatService::update_delivery_by_media_name(const std::string& peer_addr,
                                                const std::string& name,
                                                DeliveryState state, const std::string& route,
                                                const std::string& reason) {
    if (name.empty()) {
        return;
    }
    std::vector<storage::HistoryEntry>& entries = history_[peer_addr];
    if (entries.empty()) {
        entries = storage::load_history(paths_, peer_addr, ByteView(identity_.identity_key));
    }
    std::uint64_t matched_id = 0;
    for (auto entry = entries.rbegin(); entry != entries.rend(); ++entry) {
        if (entry->kind != "out" && entry->kind != "me") {
            continue;
        }
        const bool media = entry->text.rfind("[image] ", 0) == 0 ||
                           entry->text.rfind("[file] ", 0) == 0;
        if (!media) {
            continue;
        }
        const auto slash = entry->text.find_last_of("/\\");
        const std::string basename =
            slash == std::string::npos ? entry->text : entry->text.substr(slash + 1);
        if (basename != name && entry->text.find(name) == std::string::npos) {
            continue;
        }
        entry->delivery_state = std::string(delivery_state_name(state));
        entry->delivery_route = route;
        entry->delivery_reason = reason;
        if (entry->message_id) {
            try {
                matched_id = std::stoull(*entry->message_id);
            } catch (...) {
            }
        }
        break;
    }
    if (config_.profile != kTransientProfile && !entries.empty()) {
        try {
            storage::save_history(paths_, peer_addr, entries,
                                  ByteView(identity_.identity_key), retention_for(peer_addr));
        } catch (const std::exception&) {
        }
    }
    if (events_.on_delivery) {
        events_.on_delivery(DeliveryReport{peer_addr, matched_id, state, route, reason});
    }
}

void ChatService::remember_contact(const std::string& peer_addr, const std::string& preview) {
    bool changed = contacts_.remember_peer(peer_addr);
    changed = contacts_.set_last_active_peer(peer_addr) || changed;
    if (!preview.empty()) {
        changed = contacts_.touch_peer_message_meta(peer_addr, preview_of(preview),
                                                   storage::now_iso8601_utc()) ||
                  changed;
    }
    if (!changed) {
        return;
    }
    save_contacts();
    if (events_.on_contacts_changed) {
        events_.on_contacts_changed();
    }
}

storage::RetentionPolicy ChatService::retention_for(std::string_view peer_addr) const {
    storage::RetentionPolicy policy = config_.retention;
    const storage::ContactRecord* record =
        contacts_.get(storage::normalize_contact_address(peer_addr));
    if (record != nullptr && record->history_retention_days > 0) {
        policy.max_age_days = record->history_retention_days;
    }
    return policy;
}

void ChatService::save_contacts() {
    if (config_.profile == kTransientProfile) {
        return;
    }
    try {
        storage::save_contact_book(paths_.contacts(), contacts_,
                                   ByteView(identity_.identity_key));
    } catch (const std::exception& error) {
        emit_error(std::string("could not save contacts: ") + error.what());
    }
}

std::vector<storage::HistoryEntry> ChatService::history(std::string_view peer) const {
    const std::string addr(peer);
    const auto found = history_.find(addr);
    if (found != history_.end()) {
        adopt_history_message_ids(found->second);
        return found->second;
    }
    auto loaded = storage::load_history(paths_, addr, ByteView(identity_.identity_key));
    adopt_history_message_ids(loaded);
    return loaded;
}

void ChatService::clear_history(std::string_view peer) {
    const std::string want = storage::history_peer_key(peer);
    std::vector<storage::HistoryEntry> entries;
    std::vector<std::string> drop_keys;
    for (const auto& [key, rows] : history_) {
        if (storage::history_peer_key(key) != want) {
            continue;
        }
        entries.insert(entries.end(), rows.begin(), rows.end());
        drop_keys.push_back(key);
    }
    if (entries.empty()) {
        entries = storage::load_history(paths_, peer, ByteView(identity_.identity_key));
    }
    for (const storage::HistoryEntry& entry : entries) {
        purge_history_attachment(entry, config_.downloads_dir, config_.images_dir);
    }
    for (const std::string& key : drop_keys) {
        history_.erase(key);
    }
    if (config_.profile != kTransientProfile) {
        storage::delete_history(paths_, peer);
        for (const std::string& key : drop_keys) {
            if (key != peer) {
                storage::delete_history(paths_, key);
            }
        }
    }
}

bool ChatService::delete_history_entry(std::string_view peer, std::string_view message_id,
                                       std::string_view kind, std::string_view ts,
                                       std::string_view text) {
    const std::string peer_addr(peer);
    std::vector<storage::HistoryEntry>& entries = history_[peer_addr];
    if (entries.empty()) {
        entries = storage::load_history(paths_, peer_addr, ByteView(identity_.identity_key));
    }
    auto target = entries.end();
    if (!message_id.empty()) {
        for (auto entry = entries.end(); entry != entries.begin();) {
            --entry;
            if (entry->message_id.has_value() && *entry->message_id == message_id) {
                target = entry;
                break;
            }
        }
    }
    if (target == entries.end()) {
        for (auto entry = entries.end(); entry != entries.begin();) {
            --entry;
            if (entry->kind == kind && entry->ts == ts && entry->text == text) {
                target = entry;
                break;
            }
        }
    }
    if (target == entries.end()) {
        return false;
    }
    purge_history_attachment(*target, config_.downloads_dir, config_.images_dir);
    const std::string deleted_text = target->text;
    entries.erase(target);
    scrub_replies_to_deleted(entries, deleted_text);
    if (config_.profile != kTransientProfile) {
        try {
            if (entries.empty()) {
                // save_history writes nothing for an empty list and would leave
                // the old file, with the deleted row still in it.
                storage::delete_history(paths_, peer_addr);
            } else {
                storage::save_history(paths_, peer_addr, entries,
                                      ByteView(identity_.identity_key), retention_for(peer_addr));
            }
        } catch (const std::exception& error) {
            emit_error(std::string("could not save history: ") + error.what());
        }
    }
    return true;
}

bool ChatService::live(std::string_view peer) {
    std::string addr = sam::normalize_peer_address(std::string(peer));
    if (addr.empty()) {
        addr.assign(peer);
    }
    const auto found = peers_.find(addr);
    if (found == peers_.end()) {
        return false;
    }
    return live_link(found->second->link.get(), sessions_, addr);
}

bool ChatService::peer_offline_ready(std::string_view peer) const {
    const std::string addr = sam::normalize_peer_address(std::string(peer));
    const auto found = blindbox_snapshots_.find(addr);
    if (found == blindbox_snapshots_.end()) {
        return false;
    }
    return found->second.root_secret.has_value();
}

std::vector<std::string> ChatService::connected_peers() const {
    std::vector<std::string> out;
    for (const auto& [addr, peer] : peers_) {
        if (peer->link && !peer->link->closed() && peer->link->secure()) {
            out.push_back(addr);
        }
    }
    return out;
}

bool ChatService::blindbox_ready() const {
    return config_.blindbox_enabled && !replica_settings_.endpoints.empty();
}

void ChatService::save_replica_settings(storage::ReplicaSettings settings) {
    settings.endpoints = storage::normalize_replica_endpoints(settings.endpoints);
    replica_settings_ = std::move(settings);
    config_.replicas = replica_settings_;
    replica_source_ = replica_settings_.endpoints.empty()
                          ? "none"
                          : (storage::same_as_release_builtin_endpoints(replica_settings_.endpoints)
                                 ? "release-builtin"
                                 : "profile-file");
    storage::save_replica_settings(paths_.blindbox_replicas(), replica_settings_,
                                   ByteView(identity_.identity_key));
}

std::vector<groups::GroupState> ChatService::list_groups() const {
    try {
        return groups::list_states(paths_, ByteView(identity_.identity_key),
                                   ByteView(identity_.signing_seed));
    } catch (const std::exception&) {
        return {};
    }
}

std::optional<groups::StoredConversation> ChatService::load_group(
    std::string_view group_id) const {
    try {
        return groups::load_conversation(paths_, group_id, ByteView(identity_.identity_key),
                                         ByteView(identity_.signing_seed));
    } catch (const std::exception&) {
        return std::nullopt;
    }
}

groups::GroupState ChatService::create_group(std::string title,
                                             std::vector<std::string> members) {
    std::vector<std::string> roster;
    roster.push_back(groups::normalize_member_id(identity_.local_addr));
    for (const std::string& member : members) {
        const std::string id = groups::normalize_member_id(member);
        if (id.empty() || id == roster.front()) {
            continue;
        }
        roster.push_back(id);
    }
    groups::GroupState state(crypto::random_hex(12), 0, std::move(roster), std::move(title));
    return groups::upsert_state(paths_, state, ByteView(identity_.identity_key),
                                ByteView(identity_.signing_seed), 1)
        .state;
}

groups::GroupState ChatService::update_group(const std::string& group_id, std::string title,
                                             std::vector<std::string> members) {
    const std::optional<groups::StoredConversation> existing = load_group(group_id);
    if (!existing) {
        throw std::runtime_error("unknown group");
    }
    std::vector<std::string> roster;
    roster.push_back(groups::normalize_member_id(identity_.local_addr));
    for (const std::string& member : members) {
        const std::string id = groups::normalize_member_id(member);
        if (id.empty() || id == roster.front()) {
            continue;
        }
        roster.push_back(id);
    }
    groups::GroupState state(existing->state.group_id(), existing->state.epoch() + 1,
                             std::move(roster), std::move(title));
    const groups::GroupState saved =
        groups::upsert_state(paths_, state, ByteView(identity_.identity_key),
                             ByteView(identity_.signing_seed), std::nullopt)
            .state;
    nlohmann::json added = nlohmann::json::array();
    const std::string local = groups::normalize_member_id(identity_.local_addr);
    for (const std::string& member : saved.members()) {
        if (!member.empty() && !storage::same_i2p_destination(member, local)) {
            added.push_back(member);
        }
    }
    if (!added.empty()) {
        spawn_group_control(saved.group_id(),
                            {{"op", "add"},
                             {"added_member_ids", std::move(added)},
                             {"epoch", saved.epoch()},
                             {"title", saved.title()}});
    }
    return saved;
}

bool ChatService::delete_group(const std::string& group_id) {
    if (group_coordinator_) {
        group_coordinator_->forget_group(group_id);
    }
    return groups::delete_record(paths_, group_id);
}

std::optional<groups::TopologySnapshot> ChatService::group_topology(const std::string& group_id) {
    const std::optional<groups::StoredConversation> existing = load_group(group_id);
    if (!existing) {
        return std::nullopt;
    }
    groups::TopologyInputs inputs;
    inputs.local_member_id = groups::normalize_member_id(identity_.local_addr);
    const bool bb_ok = blindbox_ready();
    int offline = 0;
    int offline_without_root = 0;
    for (const std::string& member : existing->state.members()) {
        const std::string id = groups::normalize_member_id(member);
        if (id.empty() || id == inputs.local_member_id) {
            continue;
        }
        const bool live = this->live(id);
        inputs.live_by_member[id] = live;
        const session::PeerTransport* transport = sessions_.find_peer(id);
        inputs.peer_state_by_member[id] =
            transport != nullptr ? std::string(session::peer_state_name(transport->state))
                                 : std::string("disconnected");
        bool root_ready = false;
        if (bb_ok) {
            try {
                root_ready = blindbox_snapshot(id).root_secret.has_value();
            } catch (const std::exception&) {
                root_ready = false;
            }
        }
        inputs.blindbox_ready_by_member[id] = root_ready;
        if (!live) {
            ++offline;
            if (!root_ready) {
                ++offline_without_root;
            }
        }
    }
    inputs.group_blindbox_ready = bb_ok && offline > 0 && offline_without_root == 0;
    inputs.await_group_root = bb_ok && offline > 0 && offline_without_root > 0;
    for (auto it = existing->history.rbegin(); it != existing->history.rend(); ++it) {
        if (it->kind == "me" && !it->delivery_results.empty()) {
            inputs.delivery_status_by_member = it->delivery_results;
            inputs.delivery_reason_by_member = it->delivery_reasons;
            break;
        }
    }
    groups::TopologySnapshot snapshot = groups::build_observed_topology(existing->state, inputs);
    for (groups::TopologyNode& node : snapshot.nodes) {
        if (node.is_local) {
            node.label = "You";
            continue;
        }
        if (const storage::ContactRecord* rec = contacts_.get(node.member_id);
            rec != nullptr && !rec->display_name.empty()) {
            node.label = rec->display_name;
        }
    }
    return snapshot;
}

groups::GroupState ChatService::join_group_invite(std::string_view token) {
    const groups::GroupInvite invite = groups::decode_invite(token);
    // decode_invite checked the signature against the key embedded in the
    // invite. When the inviter's key is already pinned, the two must agree,
    // otherwise anyone could mint an invite "from" a known contact.
    if (const std::optional<session::TrustPin> pin =
            trust_.pin_for(std::string(sam::normalize_peer_address(invite.inviter_id)));
        pin.has_value() &&
        !crypto::constant_time_equal(as_bytes(pin->signing_key_hex),
                                     as_bytes(invite.inviter_signing_pub))) {
        throw std::runtime_error(
            "Group invite signing key does not match the inviter's pinned identity key");
    }
    groups::GroupState state(invite.group_id, invite.epoch, invite.members, invite.title);
    const groups::GroupState saved =
        groups::upsert_state(paths_, state, ByteView(identity_.identity_key),
                             ByteView(identity_.signing_seed), std::nullopt)
            .state;
    // Introduce this device to everyone already on the invite. A peer who
    // joined earlier would otherwise reject our messages as an unknown member.
    const std::string local = groups::normalize_member_id(identity_.local_addr);
    spawn_group_control(saved.group_id(),
                        {{"op", "join"},
                         {"joined_member_id", local},
                         {"epoch", saved.epoch()},
                         {"title", saved.title()}});
    return saved;
}

void ChatService::append_group_text(const std::string& group_id, std::string text) {
    const std::optional<groups::StoredConversation> existing = load_group(group_id);
    if (!existing) {
        throw std::runtime_error("unknown group");
    }
    groups::HistoryEntry entry;
    entry.kind = "me";
    entry.sender_id = identity_.local_addr;
    entry.text = std::move(text);
    entry.payload = entry.text;
    entry.created_at = storage::now_iso8601_utc();
    entry.msg_id = crypto::random_hex(16);
    (void)groups::append_history(paths_, existing->state, entry, ByteView(identity_.identity_key),
                                 ByteView(identity_.signing_seed), std::nullopt);
    emit_group_message(group_id);
}

void ChatService::emit_group_message(const std::string& group_id) const {
    // Const method, but Chats MRU for groups lives in the contact book UI map.
    auto* self = const_cast<ChatService*>(this);
    if (self->contacts_.touch_group_activity(group_id, storage::now_iso8601_utc())) {
        self->save_contacts();
    }
    if (events_.on_group_message) {
        events_.on_group_message(group_id);
    }
}

bool ChatService::ingest_group_transport(const std::string& peer_addr, const std::string& text) {
    std::optional<groups::DecodedTransportMessage> decoded;
    try {
        decoded = groups::decode_transport(text);
    } catch (const groups::WireError& error) {
        emit_error(std::string(error.what()));
        return true;
    }
    if (!decoded) {
        return false;
    }

    // The embedded roster and title are chosen by the sender. Keep the local
    // group, and refuse a frame for a group this profile has never joined.
    const std::optional<groups::StoredConversation> stored =
        load_group(decoded->state.group_id());
    if (!stored) {
        emit_error(
            "Group transport for an unknown group is rejected; use a signed invite");
        return true;
    }
    const std::string sender = groups::normalize_member_id(decoded->envelope.sender_id);
    if (sender.empty()) {
        emit_error("Group transport sender is missing");
        return true;
    }
    if (decoded->delivery_scope == groups::kDeliveryScopeRecipient) {
        if (!storage::same_i2p_destination(sender, peer_addr)) {
            emit_error("Group transport sender does not match the authenticated peer");
            return true;
        }
        if (decoded->recipient_id.has_value() &&
            !storage::same_i2p_destination(*decoded->recipient_id, identity_.local_addr)) {
            emit_error("Group transport recipient does not match this profile");
            return true;
        }
    } else if (decoded->delivery_scope == groups::kDeliveryScopeGroupBlindBox) {
        if (!decoded->signer_key.has_value() ||
            decoded->signer_key->size() != crypto::kEd25519PublicSize) {
            emit_error("Group blindbox transport is missing a valid signer key");
            return true;
        }
        const std::optional<session::TrustPin> pin = trust_.pin_for(sender);
        const std::string signer_hex = encoding::hex_encode(ByteView(*decoded->signer_key));
        if (!pin.has_value() || pin->signing_key_hex != signer_hex) {
            emit_error("Group blindbox signer key does not match the pinned sender key");
            return true;
        }
    }

    std::string op;
    std::string joined;
    if (decoded->envelope.content_type == groups::ContentType::GroupControl &&
        decoded->envelope.payload.is_object()) {
        const auto op_field = decoded->envelope.payload.find("op");
        if (op_field != decoded->envelope.payload.end() && op_field->is_string()) {
            op = op_field->get<std::string>();
            for (char& ch : op) {
                if (ch >= 'A' && ch <= 'Z') {
                    ch = static_cast<char>(ch - 'A' + 'a');
                }
            }
        }
        if (op == "join") {
            const auto joined_field = decoded->envelope.payload.find("joined_member_id");
            if (joined_field != decoded->envelope.payload.end() && joined_field->is_string()) {
                joined = groups::normalize_member_id(joined_field->get<std::string>());
            }
            if (joined.empty() || !storage::same_i2p_destination(joined, sender)) {
                emit_error("Group join may only add the authenticated sender");
                return true;
            }
        }
    }
    std::vector<std::string> added_ids;
    if (op == "add" && decoded->envelope.payload.is_object()) {
        const auto field = decoded->envelope.payload.find("added_member_ids");
        if (field != decoded->envelope.payload.end() && field->is_array()) {
            for (const nlohmann::json& item : *field) {
                if (!item.is_string()) {
                    continue;
                }
                const std::string id = groups::normalize_member_id(item.get<std::string>());
                if (!id.empty()) {
                    added_ids.push_back(id);
                }
            }
        }
    }
    if (!stored->state.has_member(sender) && op != "join") {
        emit_error("Group transport sender is not a member of the known group roster");
        return true;
    }

    std::vector<std::string> members = stored->state.members();
    const auto already_member = [&members](const std::string& id) {
        return std::any_of(members.begin(), members.end(), [&id](const std::string& member) {
            return storage::same_i2p_destination(member, id);
        });
    };
    if (op == "join" && !already_member(sender)) {
        members.push_back(sender);
    }
    // A member we already trust may introduce another address. The embedded
    // roster snapshot is not consulted, and nobody is removed.
    if (op == "add" && stored->state.has_member(sender)) {
        for (const std::string& id : added_ids) {
            if (!already_member(id)) {
                members.push_back(id);
            }
        }
    }
    std::string title = stored->state.title();
    if (op != "join" && decoded->envelope.content_type == groups::ContentType::GroupControl &&
        decoded->envelope.payload.is_object()) {
        const auto title_field = decoded->envelope.payload.find("title");
        if (title_field != decoded->envelope.payload.end() && title_field->is_string()) {
            const std::string incoming_title = title_field->get<std::string>();
            if (!incoming_title.empty()) {
                title = incoming_title;
            }
        }
    }
    const std::uint64_t epoch = std::max(
        stored->state.epoch(), std::max(decoded->envelope.epoch, decoded->state.epoch()));
    const groups::GroupState safe(decoded->state.group_id(), epoch, std::move(members), title);

    groups::HistoryEntry entry;
    const std::string local = groups::normalize_member_id(identity_.local_addr);
    entry.kind = groups::normalize_member_id(decoded->envelope.sender_id) == local ? "me" : "peer";
    entry.sender_id = decoded->envelope.sender_id;
    entry.content_type = decoded->envelope.content_type;
    if (decoded->envelope.payload.is_string()) {
        entry.text = decoded->envelope.payload.get<std::string>();
        entry.payload = entry.text;
    } else {
        entry.payload = decoded->envelope.payload;
    }
    entry.msg_id = decoded->envelope.msg_id;
    entry.group_seq = decoded->envelope.group_seq;
    entry.epoch = decoded->envelope.epoch;
    entry.created_at = decoded->envelope.created_at;
    entry.source_peer = peer_addr;
    (void)groups::append_history(paths_, safe, entry, ByteView(identity_.identity_key),
                                 ByteView(identity_.signing_seed), std::nullopt);
    emit_group_message(safe.group_id());
    return true;
}

void ChatService::ensure_group_coordinator() {
    if (group_coordinator_) {
        return;
    }
    groups::GroupCoordinator::Callbacks callbacks;
    callbacks.send_live = [this](const std::string& recipient, const groups::GroupEnvelope& envelope,
                                 const groups::RecipientDelivery& delivery)
        -> asio::awaitable<groups::TransportOutcome> {
        const std::string dest = sam::normalize_peer_address(recipient);
        const std::optional<groups::StoredConversation> conv = load_group(envelope.group_id);
        if (!conv) {
            co_return groups::TransportOutcome{false, "unknown-group", {}};
        }
        Peer* target = find_peer(dest);
        if (target == nullptr || target->link == nullptr || !target->link->secure()) {
            co_return groups::TransportOutcome{false, "no-live-session", {}};
        }
        const std::string wire =
            groups::encode_transport_v1(conv->state, envelope, delivery);
        const std::uint64_t msg_id = next_msg_id();
        target->link->send_text('U', wire, msg_id);
        co_return groups::TransportOutcome{true, "live-session", std::to_string(msg_id)};
    };
    callbacks.send_offline = [this](const std::string& recipient,
                                    const groups::GroupEnvelope& envelope,
                                    const groups::RecipientDelivery& delivery)
        -> asio::awaitable<groups::TransportOutcome> {
        const std::string dest = sam::normalize_peer_address(recipient);
        std::optional<groups::StoredConversation> conv = load_group(envelope.group_id);
        if (!conv) {
            co_return groups::TransportOutcome{false, "unknown-group", {}};
        }
        if (!ensure_replica_client()) {
            co_return groups::TransportOutcome{false, "blindbox-disabled", {}};
        }
        if (last_group_bb_msg_id_ == envelope.msg_id) {
            co_return groups::TransportOutcome{true, "blindbox-ready", {}};
        }
        blindbox::PeerSnapshot& snapshot = blindbox_snapshot(dest);
        if (snapshot.root_secret.has_value()) {
            const std::string wire =
                groups::encode_transport_v1(conv->state, envelope, delivery);
            const std::uint64_t msg_id = next_msg_id();
            const Bytes frame = protocol::encode_frame('U', as_bytes(wire), msg_id, 0);
            try {
                (void)co_await blindbox::send_pairwise(*replicas_, snapshot, identity_.local_addr,
                                                       frame, config_.blindbox, unix_now());
                save_blindbox_snapshot(dest);
                co_return groups::TransportOutcome{true, "blindbox-ready", std::to_string(msg_id)};
            } catch (const std::exception& error) {
                co_return groups::TransportOutcome{false, error.what(), {}};
            }
        }
        if (conv->blindbox_channel && conv->blindbox_channel->root_secret.has_value() &&
            conv->blindbox_channel->group_epoch == envelope.epoch) {
            try {
                const Bytes signer = identity_.signing_public;
                const Bytes payload =
                    groups::v3_signature_payload(conv->state, envelope, ByteView(signer));
                const Bytes signature = crypto::sign_data(ByteView(identity_.signing_seed),
                                                          ByteView(payload));
                const std::string wire =
                    groups::encode_transport_v3(conv->state, envelope, ByteView(signer),
                                                ByteView(signature));
                const std::uint64_t msg_id = next_msg_id();
                const Bytes frame = protocol::encode_frame('U', as_bytes(wire), msg_id, 0);
                (void)co_await blindbox::send_group(*replicas_, *conv->blindbox_channel,
                                                    identity_.local_addr, frame, config_.blindbox,
                                                    unix_now());
                groups::save_conversation(paths_, *conv, ByteView(identity_.identity_key),
                                          ByteView(identity_.signing_seed));
                last_group_bb_msg_id_ = envelope.msg_id;
                co_return groups::TransportOutcome{true, "blindbox-ready",
                                                   std::to_string(msg_id)};
            } catch (const std::exception& error) {
                co_return groups::TransportOutcome{false, error.what(), {}};
            }
        }
        co_return groups::TransportOutcome{false, "blindbox-await-root", {}};
    };
    callbacks.live_ready = [this](const std::string& peer) {
        const std::string dest = sam::normalize_peer_address(peer);
        return sessions_.live_ready(dest);
    };
    callbacks.new_msg_id = [] { return crypto::random_hex(16); };
    callbacks.now = [] { return storage::now_iso8601_utc(); };
    group_coordinator_ = std::make_unique<groups::GroupCoordinator>(std::move(callbacks));
}

asio::awaitable<void> ChatService::send_group_text(std::string group_id, std::string text) {
    const std::optional<groups::StoredConversation> existing = load_group(group_id);
    if (!existing) {
        emit_error("unknown group");
        co_return;
    }
    ensure_group_coordinator();
    group_coordinator_->prime_sequence(existing->state.group_id(), existing->next_group_seq);
    groups::SendResult result =
        co_await group_coordinator_->send_text(existing->state, identity_.local_addr, text);
    groups::HistoryEntry entry;
    entry.kind = "me";
    entry.sender_id = identity_.local_addr;
    entry.content_type = result.envelope.content_type;
    entry.text = std::move(text);
    entry.payload = entry.text;
    entry.msg_id = result.envelope.msg_id;
    entry.group_seq = result.envelope.group_seq;
    entry.epoch = result.envelope.epoch;
    entry.created_at = result.envelope.created_at;
    for (const groups::MemberDelivery& delivery : result.deliveries) {
        entry.delivery_results[delivery.recipient_id] =
            std::string(groups::delivery_status_name(delivery.status));
        entry.delivery_reasons[delivery.recipient_id] = delivery.reason;
    }
    (void)groups::append_history(paths_, existing->state, entry, ByteView(identity_.identity_key),
                                 ByteView(identity_.signing_seed), result.envelope.group_seq + 1);
    emit_group_message(existing->state.group_id());
}

void ChatService::spawn_group_control(std::string group_id, nlohmann::json payload) {
    asio::co_spawn(
        executor_,
        [this, group_id = std::move(group_id),
         payload = std::move(payload)]() mutable -> asio::awaitable<void> {
            try {
                co_await deliver_group_control(std::move(group_id), std::move(payload));
            } catch (const std::exception& error) {
                emit_error(std::string("Group membership announce failed: ") + error.what());
            }
        },
        asio::detached);
}

asio::awaitable<void> ChatService::deliver_group_control(std::string group_id,
                                                        nlohmann::json payload) {
    const std::optional<groups::StoredConversation> existing = load_group(group_id);
    if (!existing) {
        co_return;
    }
    ensure_group_coordinator();
    group_coordinator_->prime_sequence(existing->state.group_id(), existing->next_group_seq);
    const groups::SendResult result = co_await group_coordinator_->send_control(
        existing->state, identity_.local_addr, std::move(payload));
    groups::HistoryEntry entry;
    entry.kind = "me";
    entry.sender_id = identity_.local_addr;
    entry.content_type = result.envelope.content_type;
    entry.payload = result.envelope.payload;
    entry.msg_id = result.envelope.msg_id;
    entry.group_seq = result.envelope.group_seq;
    entry.epoch = result.envelope.epoch;
    entry.created_at = result.envelope.created_at;
    (void)groups::append_history(paths_, existing->state, entry, ByteView(identity_.identity_key),
                                 ByteView(identity_.signing_seed), result.envelope.group_seq + 1);
    emit_group_message(existing->state.group_id());
}

std::string ChatService::encode_group_invite(const std::string& group_id) {
    const std::optional<groups::StoredConversation> existing = load_group(group_id);
    if (!existing) {
        throw std::runtime_error("unknown group");
    }
    groups::GroupInvite invite;
    invite.invite_id = crypto::random_hex(12);
    invite.group_id = existing->state.group_id();
    invite.members = existing->state.members();
    invite.epoch = existing->state.epoch();
    invite.inviter_id = identity_.local_addr;
    invite.title = existing->state.title();
    invite.created_at = storage::now_iso8601_utc();
    return groups::encode_invite(invite, ByteView(identity_.signing_seed));
}

std::uint64_t ChatService::next_msg_id() {
    const std::uint64_t id = next_msg_id_;
    next_msg_id_ = next_msg_id_ == 0xFFFFFFFFFFFFFFFFULL ? 1 : next_msg_id_ + 1;
    return id;
}

void ChatService::adopt_peer_history_ids(const std::string& peer) const {
    const auto found = history_.find(peer);
    if (found != history_.end()) {
        adopt_history_message_ids(found->second);
        return;
    }
    adopt_history_message_ids(
        storage::load_history(paths_, peer, ByteView(identity_.identity_key)));
}

void ChatService::adopt_history_message_ids(
    const std::vector<storage::HistoryEntry>& entries) const {
    for (const storage::HistoryEntry& entry : entries) {
        if (!entry.message_id.has_value() || entry.message_id->empty()) {
            continue;
        }
        const std::string& text = *entry.message_id;
        std::uint64_t id = 0;
        const char* begin = text.data();
        const char* end = begin + text.size();
        const std::from_chars_result parsed = std::from_chars(begin, end, id);
        if (parsed.ec != std::errc{} || parsed.ptr != end || id == 0 || id < next_msg_id_) {
            continue;
        }
        next_msg_id_ = id == std::numeric_limits<std::uint64_t>::max() ? 1 : id + 1;
    }
}

void ChatService::emit_system(const std::string& message) const {
    emit_notice("system.other", "verbose", {}, message);
}

void ChatService::emit_notice(const std::string& code, const std::string& level,
                              const std::string& arg, const std::string& text) const {
    if (events_.on_notice) {
        events_.on_notice(Notice{code, level, arg, text});
    } else if (events_.on_system) {
        events_.on_system(text);
    }
}

void ChatService::emit_error(const std::string& message) const {
    if (events_.on_error) {
        events_.on_error(message);
    }
}

}  // namespace i2pchat::runtime
