# OrbitVault

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Tests](https://github.com/Irresistible-Ishan/infinteCloudStorage-discord-telegram/actions/workflows/tests.yml/badge.svg)](https://github.com/Irresistible-Ishan/infinteCloudStorage-discord-telegram/actions/workflows/tests.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)

OrbitVault is a Windows desktop application for **encrypted, mirrored backups** using your own Telegram and Discord storage. It encrypts files locally, splits them into portable packets, uploads those packets through a pool of your bots, and lets you browse, verify, and restore them later. When both platforms are configured and connected, every item is stored in both places and can be repaired from either mirror.

OrbitVault is an independent project and is not affiliated with Telegram or Discord.

## Screenshots

![OrbitVault Backup page showing parallel uploads to Telegram and Discord](docs/screenshots/backup.png)

| Discord mirror | Telegram mirror |
|---|---|
| <img src="docs/screenshots/discord-packet.png" alt="OrbitVault encrypted packet stored in Discord" width="420"> | <img src="docs/screenshots/telegram-packets.png" alt="OrbitVault encrypted packets stored in Telegram" width="420"> |

*The screenshots show a demo backup in progress and how its encrypted `.ovp` packets appear in Discord and Telegram.*

## What it does

- **Back up files and folders** from Backup. Folders are packed into a ZIP archive before encryption.
- **Encrypt before upload** with AES-256-GCM. Plaintext file contents never leave the PC.
- **Split large items** into numbered `.ovp` packets sized to fit the destination platforms.
- **Mirror to Telegram and Discord** when both are configured, using multiple bots per platform.
- **Keep a catalog** using a pinned index on Telegram and direct channel history on Discord.
- **Browse and restore** from Vault. Items can be assembled from packets spread across both mirrors.
- **Compare and repair mirrors** from Sync. Missing packets are copied from the mirror that has them to the one that does not.
- **Show live progress** for packing, encryption, uploading, indexing, scanning, loading, and resync.
- **Respect platform rate limits** with per-bot scheduling, shared Discord channel pacing, retries, and cooldowns.

## How it works

### 1. Prepare the local payload

- A single file is read as-is.
- A selected folder is archived as `<FolderName>.zip` with its relative structure preserved. Symbolic links are skipped; large archives use ZIP64.
- Only one folder can be selected per backup. Multiple individual files can be selected together.

### 2. Split and encrypt

- The encrypted-packet ceiling is **20,000,000 bytes** when Discord is not in use or when its effective bot upload limit is at least that size. Discord's default limit for bots is 20 MiB (20,971,520 bytes), so ordinary non-boosted servers use 20,000,000-byte packets.
- If Discord reports a lower upload limit, packets are capped at **9,500,000 bytes** (or the reported limit if that is even lower) so every mirror gets the same files.
- Each packet holds at most `packet_limit - 28` bytes of plaintext, leaving room for the 28-byte encryption overhead.
- Packets are numbered `1..N` and named:

  ```text
  <base>_<part>_of_<total>_<keyname>_<ext>_<method>_<size>.ovp
  ```

- Every packet is encrypted separately with AES-256-GCM and written to the local temporary work folder. If a backup fails or is paused, that folder is kept in `resume\` so the backup can continue later without repacking or re-encrypting.

### 3. Upload in parallel

- Both configured platforms upload at the same time.
- Within a platform, every healthy bot can upload. Work is pulled from a shared packet queue, and each bot gets its own worker.
- OrbitVault budgets Telegram at up to **20 messages per 60 seconds per bot** with at least 1.05 seconds between sends, and Discord at **5 messages per 5 seconds per channel** with at least 1.10 seconds between sends. Discord's limit is shared by all bots in the channel; adding Telegram bots increases total capacity, while adding Discord bots mainly improves concurrency and resilience.
- Rate-limit responses are honored with backoff. Failing bots are cooled down or retired, and their packets are retried by another bot when possible.
- A backup writes to every configured platform that is currently connected. If one mirror is temporarily unavailable, the backup can finish on the available mirror; use **Sync** and **Resync missing packets** once the other side is back.
- A hard upload failure on one platform stops only that platform's workers. The other platform keeps uploading its remaining packets, but the backup still reports failure until every enabled mirror completes.
- After a failed backup, the Backup page shows how far each mirror got and what went wrong. **Resume backup** appears when the incomplete job can be continued: it uploads only the missing packets, skips packets already stored, and then publishes the index normally. The saved job survives closing and reopening OrbitVault. Cancelling an initial backup discards it; cancelling a resumed backup or starting a new backup keeps/discards it as described under Data locations.

### 4. Publish and discover the index

- **Telegram:** After a successful backup or resync that uploaded packets to Telegram, the first available bot publishes a new index document, pins it, and unpins the previous index. The index is a plaintext JSON file named `ORBITVAULT_MANIFEST_<keyname>_<fingerprint>.ovmanifest`. Scanning reads the pinned index.
- **Discord:** There is no index message. Scanning walks the channel history from newest to oldest, reads packet attachments and captions, and stops at the current key's reset notice.
- **Vault:** Telegram metadata and Discord metadata are merged. An item is restorable when the combined packets across both mirrors cover every part.

### 5. Restore

- Vault downloads missing packets concurrently (up to six at a time), spreading parts across Telegram and Discord when both have them.
- Each packet's encrypted size is checked, then the packet is decrypted; GCM authentication rejects a wrong key or corrupted data.
- Parts are concatenated in numeric order, the restored size is checked against the recorded original size, and folder/ZIP items are extracted to a temporary session folder.
- Loaded copies are decrypted files under the OrbitVault temp folder while the app is running. They are removed when OrbitVault closes or the key is reset.

### 6. Resync mirrors

- Sync compares available parts on both platforms.
- Resync downloads missing encrypted packets from the mirror that has them and uploads them to the other mirror. Packets are copied without decrypting.
- If packets were copied to Telegram, the pinned Telegram index is refreshed.
- Resync requires both platforms to be configured and connected. It cannot recreate a packet that is missing from both mirrors; make a new backup for that item.

## Encryption

### Key derivation

OrbitVault uses one vault key per key name:

- **Key name:** 1–32 characters after normalization; ASCII letters, digits, and hyphens only. Key names are case-sensitive.
- **Passphrase:** at least 8 characters, normalized with Unicode NFC, then UTF-8 encoded.
- **Salt:** `SHA-256("OrbitVault:v1:" + key_name)`.
- **KDF:** scrypt with `N = 32768`, `r = 8`, `p = 1`, `dklen = 32` (256-bit key), `maxmem = 64 MiB`.
- **Fingerprint:** first 12 hex characters of `SHA-256("orbitvault-fp-v1:" + key_name + 0x00 + derived_key)`.

The salt is derived from the key name, so the same key name and passphrase always produce the same key and fingerprint. Use a strong, unique passphrase; the passphrase itself is never uploaded.

### Packet format

- Cipher: **AES-256-GCM**.
- Nonce: a fresh 12-byte random nonce per packet, generated with the operating system CSPRNG.
- Associated data (AAD): none.
- Stored packet: `nonce (12 bytes) || ciphertext || authentication tag (16 bytes)`.
- Overhead: 28 bytes per packet.
- Integrity: AES-GCM authentication detects a wrong key, truncation, or corrupted ciphertext.

### What the platforms can see

File contents are encrypted, but **metadata is not encrypted**. Treat the Telegram chat and Discord channel as private storage.

Packet filenames and captions expose:

- the display name (for example `Report.pdf` or `Photos.zip`)
- part number, total part count, plaintext size, and encrypted packet size
- key name, key fingerprint, item type (file or folder), and file extension
- encryption method (`aes-256-gcm`)

The Telegram pinned index is plaintext JSON. It contains key name, fingerprint, revision, item metadata, and packet references (including Telegram file/message IDs). For folder backups, the names inside the ZIP are encrypted because the ZIP itself is encrypted before upload; only the folder archive name is visible.

OrbitVault does not upload the passphrase or derived key. The derived key never leaves the PC.

### Manual recovery

The app is not required to decrypt packets; the reset notice posted to channels includes these recovery instructions:

1. Collect every `.ovp` packet for the item and read its key name from the caption or index filename.
2. Derive the 32-byte key with scrypt using the parameters above. Passphrase encoding: UTF-8 after NFC normalization. Salt: `SHA-256("OrbitVault:v1:" + key_name)`.
3. For each packet, take the first 12 bytes as the nonce and decrypt the remaining bytes with AES-256-GCM (no AAD). The last 16 bytes are the authentication tag.
4. Order decrypted parts by part number, concatenate them, and check the plaintext size.
5. If the item is a folder or its extension is `zip`, extract the resulting ZIP archive.

### Local key storage and key reset

- On Windows, bot tokens and the vault passphrase are stored in `config.json` protected with **DPAPI** for the current Windows user, so backups and restores can run without re-entering them.
- DPAPI protection is tied to the Windows account. Copying `config.json` to another account or PC does not carry the secrets with it.
- If DPAPI is unavailable, OrbitVault falls back to Base64 encoding, which is **not encryption**. Keep the data folder private.
- If the passphrase is lost and no unlocked copy exists, the vault cannot be recovered. A new key can be created, but old packets cannot be read with it.
- **Reset key** verifies the configured destinations, posts a reset notice, clears the local index and loaded session copies, and switches to a new key. It does **not** delete messages or packets from Telegram or Discord. Old packets remain in the channels but are ignored by the new key and cannot be decrypted with it. To remove them, delete them in the platforms manually.

## Performance and optimization

The local backup path was rebuilt so that folder packing and encryption do not become the bottleneck. Uploads remain paced by platform limits and available bandwidth.

### Faster folder packing

- Compressible files are deflated with zlib **level 1** instead of level 6.
- Files that are already compressed (images, audio, video, archives, PDF, Office documents, fonts) are stored directly without recompression.
- Other files are sampled (first 1 MiB) and stored if the sample does not compress meaningfully at level 1. Files smaller than 4 KiB are stored directly.
- Files are streamed in 4 MiB chunks, and progress is reported every 8 MiB rather than for every chunk.
- The result is a standard ZIP that any ZIP tool can open; only the compression choice per entry is adaptive.

### Threaded encryption pipeline

- Packet preparation now runs a bounded producer/consumer pipeline: the main thread reads chunks sequentially while up to two worker threads encrypt and write packets.
- Worker count is capped at two on multi-core CPUs (one on a single-core CPU). A bounded queue of `workers + 1` chunks keeps memory use predictable and avoids overwhelming the PC.
- Results are collected in order, so packet order and the index remain deterministic. Progress stays monotonic, cancellation remains responsive, and failed operations clean up their temporary work folder. Failed and paused backups are the exception: their work folder is kept for **Resume backup**.
- After local preparation finishes, upload begins. Preparation and upload are not overlapped, which keeps packet ordering and failure handling simple.

### Benchmarks

Measured on the development PC (Intel Core i5-11400H, 6 cores / 12 threads, Windows) using local synthetic data:

| Operation | Previous approach | Optimized approach | Result |
|---|---:|---:|---:|
| Local packet preparation, 512 MB file | ~305 MB/s (1.76 s) | ~457 MB/s (1.17 s) | ~1.5x faster |
| Folder packing, synthetic mixed data | ~62 MB/s (all entries deflate level 6) | ~273 MB/s (adaptive ZIP) | ~4.4x faster |

Folder figures come from mixed synthetic data containing already-compressed files and text; exact speed depends on file types, CPU, storage, and disk load. Upload time depends on connection speed and platform rate limits, not on these local numbers.

### Why no GPU path?

The target machine has a GPU, but OrbitVault v1 does not bundle a CUDA/GPU cryptography backend. AES-GCM already uses the CPU's AES-NI acceleration through OpenSSL, and the measured bottleneck was not raw AES throughput. Avoiding a large GPU runtime keeps installation lighter and memory use bounded; the threaded CPU pipeline and adaptive ZIP are what improved end-to-end preparation time.

## Setup

### Before you add tokens

OrbitVault accepts bot tokens, but a token only works after the bot exists and can reach the destination. Prepare at least one complete platform:

| Requirement | Telegram | Discord |
|---|---|---|
| Bot source | Create a bot with **@BotFather** (`/newbot`); one bot per uploader | Create an application and bot in the **Discord Developer Portal** |
| Destination | A private group or channel you own | A text channel in a server you manage |
| Bot access | Add every bot to the group/channel as an **administrator** with permission to send/post messages and pin messages | Invite every bot to the server with **View Channels**, **Send Messages**, **Attach Files**, **Read Message History**, and **Embed Links** |
| Destination ID | Numeric chat ID (`-100…` for supergroups/channels); use Auto-detect or paste it | Numeric channel ID copied with Developer Mode |
| Gateway intents | Not applicable | **None required**; leave Message Content and other privileged intents off |
| Credentials to enter | Bot username (without `@`) and BotFather token | Bot username and Developer Portal bot token |

**You bring your own storage:** configure Telegram only, Discord only, or both. OrbitVault ships with no channel IDs, bot tokens, or encryption keys and uploads nothing until you add your own bots, destination channels, and key in Settings. At least one platform with your destination and one working bot is required. Adding multiple bots to the same Telegram chat increases parallel upload capacity. Discord's per-channel message budget is shared, so extra Discord bots mainly add concurrency and redundancy.

Treat bot tokens like passwords. If a token is exposed, regenerate it with BotFather or reset it in the Discord Developer Portal and update Settings.

### 1. Install the app

**Requirements:** Windows 10/11, internet access, and—when running from source—Python 3.10 or newer (tested on Python 3.12). Free space in the data folder should be at least roughly the size of a backed-up file, or about twice a folder's size for folder backups while the ZIP and packets are staged.

From PowerShell in the project folder:

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Start OrbitVault by double-clicking `run.bat` (or the Desktop shortcut if one is installed), or run:

```powershell
.venv\Scripts\python -m orbitvault
```

`run.bat` expects `.venv` to exist beside it.

### 2. Prepare Telegram (optional)

1. Open Telegram and start a chat with **@BotFather**.
2. Send `/newbot`, choose a display name and a username ending in `bot`, and copy the HTTP API token.
3. Create a private group or channel for storage. Add the bot as an **administrator** with permission to send/post messages and pin messages. Repeat for every additional Telegram bot you plan to use.
4. Send any ordinary message in the group from your own account. This gives Telegram a recent update so **Auto-detect** can discover the chat. To find the ID another way, forward a message from the chat to an ID bot such as `@userinfobot`, or use the Telegram client's chat information.
5. The chat ID is a negative number, usually starting with `-100` for supergroups and channels.

Telegram bots need administrator access to post and pin the index reliably; OrbitVault never deletes channel messages, so no delete permission is required.

### 3. Prepare Discord (optional)

1. Open the [Discord Developer Portal](https://discord.com/developers/applications), create an application, open **Bot**, and reset/copy its token. Repeat for each additional bot.
2. Leave privileged gateway intents disabled. OrbitVault connects with no privileged intents and does not need the Message Content intent.
3. Create a server and a private text channel for OrbitVault, or choose an existing channel.
4. Invite each bot to the server. In **OAuth2 → URL Generator**, select the `bot` scope and permissions **View Channels**, **Send Messages**, **Attach Files**, **Read Message History**, and **Embed Links**, then open the generated URL and select your server. Discord Administrator permission is not required.
5. In the Discord client, enable **Settings → Advanced → Developer Mode**, right-click the storage channel, and choose **Copy Channel ID**.

Discord's default upload limit for bots is 20 MiB and Telegram's Bot API allows bots to download files up to 20 MiB, so OrbitVault uses 20,000,000-byte packets for ordinary servers. Boosted Discord servers allow larger files, but packets stay capped at 20,000,000 bytes so Telegram can restore them. If Discord reports a limit below 20,000,000 bytes, OrbitVault falls back to 9,500,000-byte packets (or the reported limit if lower). Both platforms still receive the same packet size for a given backup.

### 4. Add tokens and channels in OrbitVault

1. Open **Settings**.
2. In the **Discord** card, paste the **Discord Channel ID**. Click **Add bot** for each bot and enter its username (without `@`) and token.
3. In the **Telegram** card, paste the **Telegram Chat ID**, or save at least one Telegram bot first, send a message from a member account, click **Auto-detect**, and choose the chat. Click **Add bot** for each bot and enter its username (without `@`) and token.
4. Click **Save changes**. When editing an existing bot row, leave its token field blank to keep the stored token. Saved settings reconnect the bots automatically.
5. Click **Test connections** to verify the saved tokens and destination channels. Invalid or rejected bots are reported; a working bot in the same pool can continue serving uploads.

### 5. Create and lock the encryption key

1. In **Settings → Encryption key**, enter a key name (letters, digits, hyphens; case-sensitive) and a passphrase of at least 8 characters, then confirm it.
2. Click **Lock key**. This activates the key and also saves the bot and channel settings currently shown above.
3. Store the key name and passphrase safely. The protected copy in OrbitVault works only on this Windows account; there is no recovery if both the passphrase and this computer are lost.

### 6. First backup and restore

1. Open **Backup**, choose **File** or **Folder**, select the source, and click **Start backup**. If the backup fails or is paused, fix the reported problem and click **Resume backup** to continue from the packets already uploaded.
2. Watch the per-mirror progress through packing, encryption, upload, and Telegram indexing.
3. Open **Vault** and click **Rescan** to list backed-up items. Click **Load** to download, decrypt, and reassemble an item; use **Open** or **Folder** on the loaded copy.
4. Open **Sync** to compare both mirrors. If both platforms are configured and an item differs, click **Resync missing packets** to copy missing packets to the other side.

## Data locations

The default data folder is `%LOCALAPPDATA%\OrbitVault`. Set the `ORBITVAULT_DATA_DIR` environment variable to use a different folder.

| Path | Contents |
|---|---|
| `config.json` | Channel IDs, bot usernames, DPAPI-protected bot tokens, key name, fingerprint, and DPAPI-protected passphrase |
| `state.json` | Cached Telegram index and scan state for the active key |
| `logs\orbitvault.log` | Application log (rotated; Telegram bot token patterns are redacted) |
| `temp\` | Staging folder normally; temporary ZIP archives, encrypted packets, and loaded decrypted copies during operations |
| `resume\` | Saved incomplete backup (`checkpoint.json` plus its locked packet folder) for **Resume backup** |

Temporary backup and resync work folders are removed when an operation finishes. Active work folders hold an exclusive lock, so stale-temp cleanup at startup skips them; only abandoned folders without a live lock are removed. Loaded decrypted copies are removed on shutdown or key reset. A failed or paused backup instead keeps its work folder under `resume\`, where it survives restarts and is removed after a successful resume, after cancelling an initial backup, after starting a new backup, or when the encryption key is reset. The `resume\` folder stays locked while loaded, so stale-temp cleanup never removes it. Treat the whole data folder as private.

## Good to know

- **Manual backups, no file watcher:** Backups are started manually. Re-backing an item with the same name and type replaces its entry in the current key's index; OrbitVault does not keep a separate version history.
- **Nothing is deleted from the channels:** Uploaded packets, previous index messages, and old-key packets remain until you delete them in Telegram or Discord. Cancelled or failed uploads can leave unlisted packets behind (packets uploaded by an incomplete backup are reused by **Resume backup**); resync or a later backup does not remove orphaned packets.
- **Mirror outages:** If one platform is unavailable, a backup can complete on the other. Run **Sync** when both are back and use **Resync missing packets** to equalize the mirrors.
- **Unrecoverable gaps:** Resync only copies packets that exist on at least one mirror. If a packet is missing from both, back up the source item again.
- **Discord history scans:** Telegram scans are index-based, while Discord scans read channel history. Channels with a long history take longer to scan.
- **Platform terms and limits:** OrbitVault uses your own bots and storage; Telegram and Discord terms, rate limits, and file-size limits still apply.

## Development

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python -m compileall -q orbitvault tests
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m orbitvault
```

Tests run without live Telegram or Discord tokens by using fake platform adapters. GitHub Actions runs the same compile and test commands on Windows for every push and pull request.

Key modules:

- `orbitvault/engine.py` — backup, restore, resync, key reset, index handling, and local preparation pipeline
- `orbitvault/crypto.py` — scrypt key derivation, AES-256-GCM packet encryption, fingerprints, DPAPI protection
- `orbitvault/constants.py` — packet sizes, platform pacing, encryption identifiers, limits
- `orbitvault/scheduler.py` — per-bot scheduling, shared channel limits, retries, and cooldowns
- `orbitvault/packets.py` — packet naming, captions, reset notices, manifests, and recovery text
- `orbitvault/gallery.py` — mirror comparison, part availability, and resync planning
- `orbitvault/platforms/` — Telegram and Discord adapters
- `orbitvault/ui/` — PySide6 desktop interface
- `tests/` — unit tests using fake platform adapters (no live tokens required)

Never commit `config.json`, `credentials.local.txt`, bot tokens, or passphrases to source control.

## Security

Please do not open public issues containing bot tokens, passphrases, `config.json`, or `credentials.local.txt`. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## License

OrbitVault is released under the [MIT License](LICENSE).
