#pragma once

#include <boost/asio/any_io_executor.hpp>
#include <boost/asio/awaitable.hpp>
#include <boost/asio/steady_timer.hpp>
#include <cstdint>
#include <filesystem>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <set>
#include <string>
#include <string_view>
#include <vector>

#include "i2pchat/blindbox/coordinator.hpp"
#include "i2pchat/protocol/secure_frame.hpp"
#include "i2pchat/runtime/identity.hpp"
#include "i2pchat/runtime/peer_link.hpp"
#include "i2pchat/sam/client.hpp"
#include "i2pchat/session/manager.hpp"
#include "i2pchat/session/trust_store.hpp"
#include "i2pchat/storage/chat_history.hpp"
#include "i2pchat/transfer/cache_seal.hpp"
#include "i2pchat/storage/contacts.hpp"
#include "i2pchat/storage/profile_paths.hpp"
#include "i2pchat/storage/replica_settings.hpp"
#include "i2pchat/transfer/manager.hpp"
#include "i2pchat/groups/coordinator.hpp"
#include "i2pchat/groups/invite.hpp"
#include "i2pchat/groups/store.hpp"
#include "i2pchat/groups/wire.hpp"

/// The core, as a UI sees it.
///
/// One object owns the SAM session, the peer links, the trust store, the
/// on-disk profile and the offline path, and reports everything through a
/// callback struct. A front end — the TUI, the Qt client, a test — drives it
/// with a handful of coroutines and never touches a socket or a cipher.
///
/// This is what the reference implementation's 11,500-line `I2PChatCore` was,
/// minus the parts that belong to the layers underneath: framing, key
/// derivation, replica quorums, group fan-out and transfer state machines all
/// live in their own modules and are testable without a network. What is left
/// here is orchestration, and only orchestration.
///
/// Threading: everything runs on the executor handed to the constructor.
/// Callbacks fire on that executor, so a UI thread must marshal them itself.
namespace i2pchat::runtime {

struct ChatServiceConfig {
    /// Application root that holds `profiles/`.
    std::filesystem::path app_root;
    std::string profile = "default";
    /// Seals a new or rewritten identity. Empty keeps the keyring wrap (I2PK v1).
    std::string profile_password;
    sam::SamEndpoint sam;
    /// Where received files and images land. Defaults are placed under the
    /// profile directory when left empty.
    std::filesystem::path downloads_dir;
    std::filesystem::path images_dir;
    /// Keep received images out of storage: they are handed to
    /// `ChatEvents::on_image_data` and never written to `images_dir`. The
    /// history entry then carries the image name only. Requires that handler;
    /// the constructor throws without it rather than drop every picture.
    bool images_in_memory = false;
    /// Encrypt received files into `downloads_dir` with a key created for this
    /// process. `stop` wipes the key, so ciphertext left behind cannot be
    /// opened again. History stores the random id and the display name, not a
    /// plaintext copy.
    bool seal_downloads = false;
    storage::RetentionPolicy retention;
    session::SessionManagerConfig sessions;
    protocol::PaddingProfile padding = protocol::PaddingProfile::Balanced;
    /// I2CP tunnel options passed to SESSION CREATE.
    std::vector<std::pair<std::string, std::string>> sam_options{
        {"inbound.length", "4"},
        {"outbound.length", "4"},
        {"inbound.quantity", "3"},
        {"outbound.quantity", "3"},
    };
    /// Offline delivery through BlindBox replicas. Off when the profile
    /// configures no replicas, regardless of this flag.
    bool blindbox_enabled = true;
    blindbox::CoordinatorConfig blindbox;
    /// Endpoints and tokens. Loaded from the profile when left empty.
    std::optional<storage::ReplicaSettings> replicas;
    /// Whether to reach replicas through I2P rather than dialling them
    /// directly. Direct is right for a replica on the local machine only.
    bool blindbox_over_sam = true;
    std::chrono::seconds blindbox_poll_interval{25};
    /// Pin unknown signing keys on first sighting without a blocking TOFU prompt.
    bool trust_auto_accept_first_sighting = false;
    /// Inbound streams that may sit in the pre-handshake state at once. A
    /// handshake takes seconds, so a few slots serve real peers, while a
    /// stranger opening streams and going silent cannot hold more than this.
    std::size_t max_pending_inbound_handshakes = 3;
    /// Deadline for an inbound stream to complete its handshake. Shorter than
    /// the outbound guard, which covers the user's own dials.
    std::chrono::seconds inbound_handshake_timeout{30};
};

/// What happened to one outgoing message.
enum class DeliveryState {
    /// Handed to the transport, no confirmation yet.
    Sent,
    /// The peer acknowledged it.
    Delivered,
    /// Stored on the replicas for the peer to collect.
    Queued,
    Failed,
};

[[nodiscard]] std::string_view delivery_state_name(DeliveryState state);

struct DeliveryReport {
    std::string peer;
    std::uint64_t msg_id = 0;
    DeliveryState state = DeliveryState::Sent;
    /// "live" or "blindbox".
    std::string route;
    std::string reason;
};

/// Structured service notice. `level` is "user" (actionable, always shown),
/// "verbose" (technical, only in the detailed log) or "peer_state" (drives the
/// contact status badge instead of a chat line). `arg` carries the one
/// variable part of the message (peer or local address), `text` is the
/// English fallback.
struct Notice {
    std::string code;
    std::string level;
    std::string arg;
    std::string text;
};

struct ChatEvents {
    /// When set, every service message goes here instead of `on_system`.
    std::function<void(const Notice& notice)> on_notice;
    std::function<void(const std::string& message)> on_system;
    std::function<void(const std::string& message)> on_error;
    /// A history entry was appended for `peer`, incoming or outgoing. The entry
    /// is already persisted.
    std::function<void(const std::string& peer, const storage::HistoryEntry& entry)>
        on_history;
    std::function<void(const DeliveryReport& report)> on_delivery;
    std::function<void(const std::string& peer, session::PeerState state,
                       const std::string& reason)>
        on_peer_state;
    std::function<void(session::TransportState state, const std::string& reason)>
        on_transport_state;
    std::function<void(const std::string& peer, const transfer::Progress& progress)>
        on_transfer;
    std::function<void(const std::string& peer, const std::filesystem::path& path)>
        on_file_received;
    /// A received file when `seal_downloads` is set, instead of
    /// `on_file_received`. Fires before the history line, so a UI can index
    /// the ciphertext path before it sees `[file] <id> <name>`.
    std::function<void(const std::string& peer, const std::string& id,
                       const std::string& display_name, const std::filesystem::path& path)>
        on_sealed_file;
    std::function<void(const std::string& peer, const std::filesystem::path& path)>
        on_image_received;
    /// A received image when `ChatServiceConfig::images_in_memory` is set,
    /// instead of `on_image_received`. Fires before the `[image] <name>`
    /// history entry is appended, so a UI that looks the bytes up by name on
    /// `on_history` already has them.
    std::function<void(const std::string& peer, const std::string& name, const Bytes& data)>
        on_image_data;
    /// A peer sent a text-rendered image, lines joined by newlines.
    std::function<void(const std::string& peer, const std::string& text)> on_image_text;
    /// Whether to accept an offered file. Unset means accept.
    std::function<bool(const std::string& peer, const std::string& name,
                       std::uint64_t size)>
        accept_file;
    /// Like `accept_file` but may defer: the UI then answers later through
    /// `respond_file_offer`, and the receiving coroutine is never blocked on
    /// a dialog. Takes precedence over `accept_file` when both are set.
    std::function<transfer::OfferDecision(const std::string& peer, const std::string& name,
                                          std::uint64_t size)>
        offer_file;
    /// First sighting or key change. Unset means reject a changed key and
    /// accept a first sighting, which is what trust on first use means.
    session::TrustPromptHandler on_trust_prompt;
    std::function<void()> on_contacts_changed;
    /// Group list or an open group's history changed.
    std::function<void(const std::string& group_id)> on_group_message;
    /// The local address became known, once the SAM session is up.
    std::function<void(const std::string& local_addr)> on_local_address;
    /// Peer asked us to push our avatar (``.i2pchat-avatar.jpg``).
    std::function<void(const std::string& peer)> on_avatar_request;
    /// Audio/video call signaling payload after ``__SIGNAL__:`` (e.g. ``CALL_INVITE|…``).
    std::function<void(const std::string& peer, const std::string& payload)> on_call_signal;
};

class ChatService {
public:
    ChatService(asio::any_io_executor executor, ChatServiceConfig config,
                ChatEvents events = {});
    ~ChatService();

    ChatService(const ChatService&) = delete;
    ChatService& operator=(const ChatService&) = delete;

    /// Open the profile, create the SAM session and start accepting peers.
    ///
    /// Throws on a failure that leaves the service unusable — no router, or a
    /// profile that cannot be opened. A missing replica configuration is not
    /// such a failure: the live path works without one.
    asio::awaitable<void> start();

    /// Close every peer link and the SAM session, and flush state to disk.
    asio::awaitable<void> stop();

    /// Dial a peer and complete the handshake. `peer` may be a base32 address,
    /// a `.b32.i2p` host or a full I2P-base64 destination.
    ///
    /// Returns false when the peer could not be reached or the handshake was
    /// refused; the reason is reported through `on_error`.
    ///
    /// `user_initiated` clears a prior Disconnect hang-up so Connect can dial
    /// again. Auto-reconnect leaves it false and aborts if the user hung up.
    /// Inbound from the peer after hang-up is still accepted (clears the flag).
    asio::awaitable<bool> connect_peer(std::string peer, bool user_initiated = false);
    void disconnect_peer(std::string_view peer);
    /// Seal the open identity with a new password. An empty password removes it.
    void set_profile_password(std::string password);

    /// Send a chat message, splitting it into protocol-sized parts.
    ///
    /// Takes the live channel when the peer has one, and the offline path
    /// otherwise. `force_offline` skips the reconnect wait and writes BlindBox
    /// immediately. Returns the message id of each part, in order; empty when
    /// nothing could be sent.
    asio::awaitable<std::vector<std::uint64_t>> send_text(std::string peer,
                                                          std::string text,
                                                          bool force_offline = false);

    /// Send a file over the live channel. Offline file transfer is not part of
    /// the protocol: the peer has to be connected.
    asio::awaitable<bool> send_file(std::string peer, std::filesystem::path path);
    /// Send an image, inline when the peer can display it.
    asio::awaitable<bool> send_image(std::string peer, std::filesystem::path path);

    /// Send an authenticated control signal to a live peer (e.g. AVATAR_REQUEST).
    bool send_signal(std::string_view peer, std::string_view signal_payload);

    /// Answer a file offer that `offer_file` deferred. Returns false when the
    /// peer has no offer waiting any more.
    bool respond_file_offer(std::string_view peer, bool accept);

    /// Finish a Deferred TOFU on a live link after FINISHED. Returns true when
    /// a waiting inbound/outbound handshake consumed the answer (so Connect
    /// from the peer can succeed without a reverse redial).
    bool complete_deferred_trust(std::string_view peer, bool accept);

    /// Decrypt one file written under `seal_downloads` into `dest`. False when
    /// the session key is already gone or the ciphertext does not authenticate.
    bool unseal_download(const std::filesystem::path& src,
                         const std::filesystem::path& dest) const;

    /// Collect whatever the replicas are holding for every known peer. Called
    /// on a timer while the service is running; exposed for the UI's manual
    /// "check now" and for tests.
    asio::awaitable<std::size_t> poll_blindbox();

    [[nodiscard]] const ProfileIdentity& identity() const { return identity_; }
    [[nodiscard]] const std::string& local_addr() const { return identity_.local_addr; }
    [[nodiscard]] const storage::ProfilePaths& paths() const { return paths_; }
    [[nodiscard]] session::SessionManager& sessions() { return sessions_; }
    [[nodiscard]] session::TrustStore& trust() { return trust_; }
    [[nodiscard]] storage::ContactBook& contacts() { return contacts_; }
    /// Persist the contact book. The service saves it itself on every change it
    /// makes; a UI that edits it directly must call this.
    void save_contacts();

    [[nodiscard]] std::vector<storage::HistoryEntry> history(std::string_view peer) const;
    /// Drop the conversation: the in-memory copy, the history file, and cached
    /// attachments that live under this profile's downloads or images directory.
    /// A path outside those directories is left alone.
    void clear_history(std::string_view peer);
    /// Drop one row from a conversation, in memory and on disk. A non-empty
    /// `message_id` is matched first; otherwise (or when it finds nothing) the
    /// row is matched by `kind`, `ts` and `text`. The last such row goes, so a
    /// repeated line costs the newest copy. Returns whether a row was removed.
    bool delete_history_entry(std::string_view peer, std::string_view message_id,
                              std::string_view kind, std::string_view ts,
                              std::string_view text);
    [[nodiscard]] bool live(std::string_view peer);
    [[nodiscard]] bool peer_offline_ready(std::string_view peer) const;
    [[nodiscard]] std::vector<std::string> connected_peers() const;
    /// True when the offline path is configured and usable.
    [[nodiscard]] bool blindbox_ready() const;
    [[nodiscard]] bool blindbox_enabled() const noexcept { return config_.blindbox_enabled; }
    [[nodiscard]] const storage::ReplicaSettings& replica_settings() const {
        return replica_settings_;
    }
    [[nodiscard]] std::string_view replica_source() const noexcept { return replica_source_; }
    void save_replica_settings(storage::ReplicaSettings settings);
    void set_retention(storage::RetentionPolicy policy) { config_.retention = policy; }
    [[nodiscard]] bool running() const noexcept { return running_; }
    /// Last outbound file/image offer id for a live peer (0 if unknown).
    [[nodiscard]] std::uint64_t last_outbound_file_msg_id(std::string_view peer) const;

    [[nodiscard]] std::vector<groups::GroupState> list_groups() const;
    [[nodiscard]] std::optional<groups::StoredConversation> load_group(
        std::string_view group_id) const;
    groups::GroupState create_group(std::string title, std::vector<std::string> members);
    groups::GroupState update_group(const std::string& group_id, std::string title,
                                    std::vector<std::string> members);
    bool delete_group(const std::string& group_id);
    groups::GroupState join_group_invite(std::string_view token);
    void append_group_text(const std::string& group_id, std::string text);
    asio::awaitable<void> send_group_text(std::string group_id, std::string text);
    [[nodiscard]] std::string encode_group_invite(const std::string& group_id);
    [[nodiscard]] std::optional<groups::TopologySnapshot> group_topology(
        const std::string& group_id);

private:
    struct Peer;

    Peer& ensure_peer(const std::string& peer_addr);
    Peer* find_peer(std::string_view peer_addr);
    /// Global retention policy, with the contact's own age limit (days > 0) taking
    /// its place when one is set.
    [[nodiscard]] storage::RetentionPolicy retention_for(std::string_view peer_addr) const;

    void attach_link(Peer& peer, std::shared_ptr<PeerLink> link);
    void wire_transfers(Peer& peer);
    [[nodiscard]] PeerLinkConfig link_config(const std::string& peer_addr,
                                             session::ConnectionDirection direction);

    void on_frame(const std::string& peer_addr, const PeerFrame& frame);
    void on_signal(const std::string& peer_addr, const protocol::Signal& signal);
    void try_request_incoming_file_resume(const std::string& peer_addr);
    asio::awaitable<bool> send_file_resume(std::string peer, std::filesystem::path path,
                                           std::uint64_t offset);
    /// Stop an outbound file the user cancelled. Clears resume state so a later
    /// FILE_RESUME cannot read the file.
    bool stop_outgoing_if_cancelled(const std::string& peer_addr,
                                    transfer::OutgoingTransfer& outgoing);
    void on_link_closed(const std::string& peer_addr, const std::string& reason,
                        std::shared_ptr<PeerLink> link = {});
    void on_text(const std::string& peer_addr, const std::string& text,
                 std::uint64_t msg_id);
    bool ingest_group_transport(const std::string& peer_addr, const std::string& text);
    void ensure_group_coordinator();
    void emit_group_message(const std::string& group_id) const;
    /// Fan a membership control out to the current roster. Used when someone
    /// joins or the local roster gains an address the others may not know yet.
    void spawn_group_control(std::string group_id, nlohmann::json payload);
    asio::awaitable<void> deliver_group_control(std::string group_id, nlohmann::json payload);
    void on_established(PeerLink& link);
    /// When transport becomes Ready, clear stuck dials and redial eligible peers.
    void on_transport_ready(const std::string& reason);
    /// Redial a peer that already had a secure channel (20s…180s backoff).
    /// ``immediate`` skips the first wait (channel desync / replay tear-down).
    void schedule_auto_reconnect(Peer& peer, bool immediate = false);
    /// Offer the peer a BlindBox root if this side is the one that offers and
    /// the channel has none, or the current one is due for replacement.
    void offer_blindbox_root(const std::string& peer_addr);

    asio::awaitable<void> accept_loop();
    asio::awaitable<void> blindbox_loop();
    /// Probe SAM every few seconds; recreate the control session after router restarts.
    asio::awaitable<void> sam_health_loop();
    asio::awaitable<void> reconnect_sam_control();
    asio::awaitable<bool> send_offline(const std::string& peer_addr, std::string text,
                                       std::uint64_t msg_id);
    asio::awaitable<std::size_t> collect_from_peer(const std::string& peer_addr);
    asio::awaitable<std::size_t> collect_from_groups();

    /// Resolve a user-supplied peer string to a full destination.
    asio::awaitable<std::string> resolve_destination(const std::string& peer);

    void append_history(const std::string& peer_addr, storage::HistoryEntry entry);
    void update_delivery(const std::string& peer_addr, std::uint64_t msg_id,
                         DeliveryState state, const std::string& route,
                         const std::string& reason = {});
    /// Match `[image]/[file] …/name` history rows when ACK carries a filename only.
    void update_delivery_by_media_name(const std::string& peer_addr, const std::string& name,
                                       DeliveryState state, const std::string& route,
                                       const std::string& reason = {});
    void remember_contact(const std::string& peer_addr, const std::string& preview);
    void emit_system(const std::string& message) const;
    void emit_notice(const std::string& code, const std::string& level, const std::string& arg,
                     const std::string& text) const;
    void emit_error(const std::string& message) const;
    [[nodiscard]] std::uint64_t next_msg_id();
    /// Keep [next_msg_id_] past every id already stored for this peer.
    /// Local and remote counters both start at 1, and the local counter is not
    /// kept across process starts.
    void adopt_peer_history_ids(const std::string& peer) const;
    void adopt_history_message_ids(const std::vector<storage::HistoryEntry>& entries) const;
    [[nodiscard]] blindbox::PeerSnapshot& blindbox_snapshot(const std::string& peer_addr);
    void save_blindbox_snapshot(const std::string& peer_addr);
    [[nodiscard]] bool ensure_replica_client();

    asio::any_io_executor executor_;
    ChatServiceConfig config_;
    /// Present only when `seal_downloads` is set. Wiped in `stop` and in the destructor.
    std::shared_ptr<transfer::SessionSeal> seal_;
    ChatEvents events_;
    storage::ProfilePaths paths_;
    ProfileIdentity identity_;
    session::TrustStore trust_;
    storage::ContactBook contacts_;
    session::SessionManager sessions_;
    std::shared_ptr<sam::SamSession> sam_;
    std::optional<sam::SessionOptions> sam_session_options_;
    bool sam_reconnect_inflight_ = false;
    std::shared_ptr<blindbox::ReplicaClient> replicas_;
    storage::ReplicaSettings replica_settings_;
    std::string replica_source_ = "none";
    std::map<std::string, std::unique_ptr<Peer>> peers_;
    /// Loaded lazily and kept in memory: every send and poll touches it.
    std::map<std::string, blindbox::PeerSnapshot> blindbox_snapshots_;
    /// Conversations opened this run. Held in memory because a history file is
    /// rewritten whole on every append.
    std::map<std::string, std::vector<storage::HistoryEntry>> history_;
    mutable std::uint64_t next_msg_id_ = 1;
    /// Inbound links accepted but not yet through the handshake, by identity.
    /// Capped by `max_pending_inbound_handshakes`.
    std::set<PeerLink*> pending_inbound_;
    bool running_ = false;
    bool stopping_ = false;
    /// Cancelled by stop() so start()'s tunnel-warmup wait does not outlive us.
    std::unique_ptr<asio::steady_timer> warmup_timer_;
    std::unique_ptr<groups::GroupCoordinator> group_coordinator_;
    std::string last_group_bb_msg_id_;
};

}  // namespace i2pchat::runtime
