# TabTabGo Storage

File storage for .NET: one port (`IStorageProvider`), three providers (AWS S3, Azure Blob, local disk), a `File`
entity and `FileService<TFile>` (upload, replace, update, read, delete, image thumbnails), and an EF Core model
builder. This is the **v11 line** (`net11.0`, package version `11.x`, depends on `TabTabGo.Core`
11.0.0 or later 11.x). The v10 line (`net10.0`, Core 10) and the v8 line (`net8.0`, Core 8.0.1+) carry the same fixes for applications
that are not on .NET 11; the .NET 8 runtime is out of support from 2026-11-10.

## Packages

| Package | What it is |
|---|---|
| `TabTabGo.Storage` | Domain and ports: `IStorageProvider`, `File`/`IFile`, `StoragePath`, `FileUpload`, `StorageException`, `ContentTypeMap`, `InMemoryStorageProvider` for tests. No ASP.NET Core dependency. |
| `TabTabGo.Storage.Services` | `FileService<TFile>`, `ImageService` (SkiaSharp), dependency-injection setup, `IFormFile.ToFileUpload()` |
| `TabTabGo.Storage.Data.EF` | `StorageModelsBuilder`, `StorageDbContext`, `StorageDbProvider`. Ships no migrations. |
| `TabTabGo.Storage.Aws` | S3 provider (AWS SDK for .NET v4) |
| `TabTabGo.Storage.Azure` | Azure Blob provider (connection string or managed identity) |
| `TabTabGo.Storage.FileStorage` | Local file-system provider |

Release lines: **v8** (.NET 8 - note .NET 8 support ends 2026-11-10, so v8 is a bridge line), **v10** (.NET 10 LTS, the
long-term home) and **v11** (this one: .NET 11, `11.x`). Fixes land on v8 first and are merged forward.

## Choosing a provider

| Need | Provider |
|---|---|
| Containers/Kubernetes, many instances, durable object storage on AWS | `.Aws` |
| Azure hosting, managed identity | `.Azure` |
| Single host, development, on-premises | `.FileStorage` (keep the root outside the web root) |
| Tests of your own code | `InMemoryStorageProvider` (`TabTabGo.Storage.Testing`) |

## Quick start

Register exactly one provider; credentials do not belong in configuration.

```csharp
// S3: leave AccessKey/SecretKey empty to use the IAM role / default AWS credential chain.
services.AddTabTabGoS3Storage(configuration.GetSection("aws"));        // aws:BucketName, aws:Region

// Azure: a token credential chosen by the host (managed identity), no account key.
services.AddTabTabGoAzureBlobStorage(new Uri("https://account.blob.core.windows.net"), new DefaultAzureCredential());

// Local disk
services.AddTabTabGoFileStorage(configuration.GetSection("PathSettings")); // PathSettings:RootPath, FileTypePaths:Image ...

// File service over your unit of work (for example StorageDbProvider from .Data.EF)
services.AddTabTabGoStorageServices<TabTabGo.Storage.Entities.File>(o => o.MaxFileSizeBytes = 20_000_000);
```

Upload:

```csharp
var file = await fileService.Upload(new File { Title = "Invoice", FileType = FileType.PDF, CreatedBy = user },
                                    formFile.ToFileUpload(), cancellationToken);
```

## Provider contract

Every provider passes the same contract suite:

- `RetrieveAsync` / `OpenReadAsync` return `null` only when the object does not exist (S3 also answers 403 for a missing key without `s3:ListBucket`, which is reported as not found with a warning log); `RetrieveAsync` returns a
  seekable stream at position 0.
- `StoreAsync` returns the stored relative path and never `null`; it **overwrites** unless
  `StorageWriteOptions.Overwrite = false`.
- `DeleteAsync` is idempotent (a missing object is a no-op).
- Any other failure throws `StorageException` (an `ApiException`: 400 for an invalid path, 409 for an existing object
  when overwrite is off, 502 for upstream failures). It carries provider, operation, container and path, never a
  credential or a signed URL.
- Every path goes through `StoragePath.Normalize`: `\` becomes `/`, duplicate separators collapse; rooted, UNC and
  drive paths, `.`/`..` segments, `:`, control characters and Unicode format characters (category Cf) are rejected, and over-long paths (file-system segment > 255 UTF-8 bytes, S3 key > 1024 UTF-8 bytes, Azure blob name > 1024 characters) are a 400 `STORAGE_INVALID_PATH`.

## Security notes

- **Store outside the web root.** Files served by static-file middleware execute in the browser. `PathService`
  logs a warning when the storage root is under `wwwroot`.
- **Denied extensions.** `StorageServiceOptions.DeniedExtensions` refuses HTML, SVG, XML/XHTML/XSL, JavaScript and
  executables by default; use `AllowedExtensions` for an allow-list. An extension is at most 10 characters.
- **Reads have no `IsValidTo*` hook.** `GetFile` / `GetImage` by id go through `GetKeyPredicate`; to scope reads per tenant or
  owner, override `GetKeyPredicate(long id)`. The default is `FileId == id && IsEnabled`: an override that drops the `IsEnabled`
  filter makes soft-deleted files readable again, so it must re-add it (`entity.FileId == id && entity.IsEnabled && <your scope>`).
- **The default deny-list is not exhaustive.** It does not list `.asp`, `.ashx`, `.asmx`, `.cshtml`, `.vbs`, `.wsf`, `.jar`,
  `.msi`, `.scr`, `.lnk`, `.mht`, `.xaml`, `.htc` or `.phtml`. They were left out on purpose: adding them would refuse uploads
  that 6.x and 8.0.0 accept, which is a breaking change, so the list can only grow in a major version. They are not
  browser-executable through this library, because content types come from the extension and script-capable types are never
  mapped to their native type (served as `application/octet-stream`). If your host executes or opens such files, set
  `DeniedExtensions` to a longer list or, better, use the `AllowedExtensions` allow-list.
- **Retries, concurrency and host transactions (scoped update and delete).**
  - A retrying execution strategy runs the scoped `UpdateChanges` operation again after a transient failure, so `IsValidToUpdate`,
    `EnsureValidToUpdate` and `PreUpdate` run again too: keep them repeatable. A `PreUpdate` with an external side effect (an email, a
    call to another service) can fire twice. `PostUpdate` and the removal of the old objects run once, after the commit.
  - An *ambiguous* commit (a transient failure that in fact committed) is retried from the database: the retry sees the committed
    row, so the objects of the old file type may stay in storage as orphans. They are harmless but not reclaimed.
  - The scope of a scoped delete or update is part of the load query, but there is a window between the load and the save: if the
    columns the scope tests change concurrently, the check can be stale (the same as in Core). The scoped update re-checks the scope
    in the database after the save and rolls back; the scoped delete does not.
  - Inside a transaction **you** opened, the scoped update checks the merged entity against the scope **before** saving (a scope that
    cannot be evaluated in memory falls back to the check after the save) and refuses a file type change with 409. It cannot undo a
    save you commit anyway, and `PostUpdate` still runs before your commit.
- **Content type comes from the extension**, never from the client (`ContentTypeMap`). Script-capable types are
  never mapped to their native type, and signed URLs only override the response type to the type of the object's
  own extension (the caller's string is never echoed).
- **Image resize to a path is all-or-nothing.** `IImageService.Resize(..., string outputPath, ...)` encodes in memory and
  writes the file only on success: a corrupt or oversized image leaves no new file and never truncates an existing one.
- **Generated names validate the extension.** The `StoreAsync(byte[], extension, container)` overload of every provider
  (disk, S3, Azure) accepts `[A-Za-z0-9]` extensions only and throws `STORAGE_INVALID_PATH` otherwise.
- **Azure `Overwrite = false`** reports `STORAGE_OBJECT_EXISTS` only for `BlobAlreadyExists` / a failed `If-None-Match`;
  other 409s (container being deleted, lease conflicts) surface as the generic storage failure.
- **Updates cannot move files.** `FilePath`, `FileSize`, `FileExtension`, `OriginalFileName` and
  `OriginalMediaType` change only through `Upload` / `Replace`.
- **Signed URLs are served by the storage provider, without our headers** (no `X-Content-Type-Options: nosniff`). They
  therefore only ever carry the content type of the object's own extension, `text/plain` is never inline, and active
  content is always an attachment.
- **Credentials:** use an IAM role (S3) or managed identity (Azure). Presigned URLs and SAS live between 1 minute
  and 7 days; a SAS signed with a token credential (user-delegation key) is capped slightly below that, at 6 days 23 hours 54 minutes, because Azure limits the key to 7 days from its start and the start is placed 5 minutes back for clock skew.
- Thumbnail generation rejects images over `ImageServiceOptions.MaxPixels` (decompression-bomb guard).
- **S3 uploads of non-seekable streams are buffered in memory** (the SDK needs the length), so keep `StorageServiceOptions.MaxFileSizeBytes` (default 50 MiB) bounded: raising it or removing it raises per-upload memory with it.
- **`StoragePath` accepts segments with a trailing dot or space** (for example `a./b`). They alias to `a/b` on Windows with the file-system provider only; S3 and Azure keep them distinct. Do not rely on such names being distinct on Windows.

## Upgrading from 11.0.0

11.0.1 changes no Storage API; it moves the image library.

| Change | Migration |
|---|---|
| `TabTabGo.Storage.Services` depends on **SkiaSharp 4.159.0** (was 4.154.0 in 11.0.0; 3.119.4 before 10.0.0), Skia m159 (spec SB53) | an app that references `SkiaSharp` or any `SkiaSharp.NativeAssets.*` package itself moves **all** of them to 4.159.0 or later in one step: a lower direct reference fails restore (NU1605), and a mismatched native library under the managed one throws `TypeInitializationException` at the first image call |
| SkiaSharp 4.159.0 ships no **linux-x86** (32-bit glibc) native library; linux-x64 / arm64 / arm, linux-musl-x64 / arm64 / arm, win-x64 / x86 / arm64 and osx are shipped (spec SB54) | none on any runtime Microsoft supports (Microsoft ships no supported .NET runtime for linux-x86) |

## Upgrading from 10.x to 11.0.0

v11 is intended to only add API relative to 10.0.0; `python3 scripts/apicompat.py` verifies that once 10.0.0 is published (it refuses to run before that). What changes:

| Change | Migration |
|---|---|
| `net11.0` only; `TabTabGo.Core` `[11.0.0, 12.0.0)`; EF Core / Microsoft.Extensions 11.0.0 | consume the Core 11 line |
| `Microsoft.Extensions.Options`, `Logging.Abstractions`, `DependencyInjection.Abstractions` and `Hosting.Abstractions` are part of the .NET 11 platform (`Microsoft.NETCore.App`, no ASP.NET shared framework needed; checked by running a plain `net11.0` console app against the packed packages) and are no longer package references (NU1510) | none |
| `Microsoft.Extensions.TimeProvider.Testing` / `Diagnostics.Testing` 11.0.0 (test projects) | none |

## Upgrading from 8.x to 10.0.0

v10 only adds API relative to 8.0.0 (`python3 scripts/apicompat.py` proves it). What changes:

| Change | Migration |
|---|---|
| `net10.0` only; `TabTabGo.Core` `[10.0.0, 11.0.0)`; EF Core / Microsoft.Extensions 10.0.14 | consume the Core 10 line |
| Nullable reference warnings are errors in this repository; `ExtraProperties` is `IDictionary<string, object?>` (Core 10) | annotate; no runtime change |
| `StorageDbProvider(null, logger)` throws `ArgumentNullException` (Core 10 refuses a null context; Core 8 accepted it and saved nothing) | pass the context |
| Core 10 scoped overloads `Delete(id, scope)`, `Delete(ids, scope)`, `CanDelete(id/ids, scope)`, `UpdateChanges(id, entity, scope)` run through `FileService` (same hooks, same allow-list, restore of storage-owned state, soft delete): a file outside the scope or already soft-deleted is a 404; `UpdateChanges` with a scope runs in a transaction and is rolled back (404) when the change leaves the scope; the old objects are removed and `PostUpdate` runs after the commit | use them for tenant scoping; do not override `UpdateChanges(id, entity, ct)` expecting the scoped overload to call it. Scoped `Delete(ids, scope)` is **all-or-404**: every id must name an enabled file inside the scope, otherwise nothing is deleted. The unscoped `Delete(ids)` is more lenient (as in 8.x): it skips ids that do not exist or are already soft-deleted |
| The scoped `UpdateChanges` takes one copy of the client entity before its transaction and reuses it on every retry of a retrying execution strategy | none |
| **Host transactions.** The scoped `UpdateChanges` removes the old objects (after a file type change) and runs `PostUpdate` after its own unit of work returns. Inside a transaction that **you** opened, that is before you commit. A scoped update that changes the file type is therefore refused with 409 `RELOCATION_IN_HOST_TRANSACTION`; a scoped update that does not change it works, but `PostUpdate` still runs before your commit, so keep its side effects idempotent or run the update outside your transaction. The pre-save scope check also runs in memory there: a scope the in-memory evaluation cannot handle (for example `EF.Functions.Like`) is refused with 404 instead of being let through, so use plain comparisons in a scope you pass inside a host transaction | spec backlog BL-4 |
| `EnsureExtraPropertiesWithinLimits(file)` (public, Core 10) applies this service's `MaxExtraPropertyKeys` / `MaxExtraPropertiesBytes` (400 `EXTRA_PROPERTIES_TOO_LARGE`) | none |
| `PreferServiceKeyPredicate` is `true`: Core's `CountByKeys` and `GetDeleteValidationAsync` hide soft-deleted files | none |
| `GetChanges()` of the unit of work returns `IReadOnlyList<EntityChange>` (Core 10) | custom `IUnitOfWork` wrappers must follow |
| SkiaSharp 4.154.0 (was 3.119.4) | none for callers (the ImageService tests assert dimensions, formats and EXIF orientation on 4.x) |
| `Azure.Storage.Blobs` 12.30.1 (was 12.27.0) | none |
| `Microsoft.Extensions.Hosting.Abstractions`, `Options`, `Logging.Abstractions` 10.0.14 | none |
| **S3 403 on a read is "not found"** (owner decision, BL-2): S3 answers 403 for a missing key when the caller lacks `s3:ListBucket`, so `RetrieveAsync` and `OpenReadAsync` return `null` on a 403 whose error code is `AccessDenied`, and `ExistsAsync` returns `false` on a 403 HEAD. `AccessDenied` also covers a KMS decrypt denial, a missing `s3:GetObject`, an explicit bucket or VPC-endpoint policy `Deny` and a service control policy: **all of them are reported as not found**, so alert on the warning below. A HEAD answer has no body and never carries a specific code (the SDK reports `ErrorCode` `Forbidden`), so on `ExistsAsync` a credential, signature, clock or account fault (`InvalidAccessKeyId`, `SignatureDoesNotMatch`, `RequestTimeTooSkewed`, `AccountProblem`, `AllAccessDisabled`) also returns `false`, logged with the code `Forbidden`; it surfaces on the next read or write. On `RetrieveAsync` / `OpenReadAsync` those codes and `InvalidObjectState` still throw, as do writes, deletes and signing. The mapping logs one warning with the fixed event id 4403 `S3ReadForbiddenAsNotFound` carrying the provider, operation, container, file extension, a 12-hex-character SHA-256 prefix of the normalised path, the S3 error code, the request id and the status (never the raw path, key, bucket, credentials or URLs). The hash cannot be reversed for random names (`FileService` paths are GUIDs), but a guessable caller-chosen name can be confirmed by hashing candidates. The warning needs the injected logger (the unsupported parameterless constructor throws) | grant the role `s3:ListBucket` on the bucket to tell a missing key from a permission fault. Ops: alert on event 4403 `S3ReadForbiddenAsNotFound`; without `s3:ListBucket` every legitimate miss logs it too, so expect noise until the permission is granted |
| **Length limits on paths** (400 `STORAGE_INVALID_PATH`, not a 502): a file-system path segment is at most 255 UTF-8 bytes; an S3 object key is at most 1024 UTF-8 bytes including `<container>/` (a container of 1023 bytes or more is a 400 `STORAGE_INVALID_CONTAINER`); an Azure blob name is at most 1024 characters | keep caller-chosen paths short; `FileService` GUID paths are far below the limits |
| **Unicode format characters (category Cf, for example U+202E right-to-left override, U+200B zero-width space, U+00AD soft hyphen) are rejected** by `StoragePath` on every provider and in `InMemoryStorageProvider` (400 `STORAGE_INVALID_PATH`); a ZWJ emoji family sequence needs U+200D, a Cf character, so it is rejected by design. **Objects already stored with such a character in their name can no longer be read, checked or deleted through the provider (400)** | strip them from caller-supplied names; read and rename existing objects with the native SDK (S3 / Azure / file system) before upgrading callers |
| Tests run on Microsoft.Testing.Platform: `dotnet test --solution TabTabGo.Storage.sln` | see Building |

## Upgrading from 6.x

| Change | Migration |
|---|---|
| `net10.0` only (8.x: `net8.0`); Core 10.0.0 (8.x: 8.0.1) | consume the matching Core line |
| AWS SDK v3 to v4 | move every `AWSSDK.*` package of the app to 4.x |
| `IFile.FormFile` removed | `Upload(entity, formFile.ToFileUpload())`; `Create(entity)` now returns 400 `FILE_CONTENT_REQUIRED`. Add `<FrameworkReference Include="Microsoft.AspNetCore.App" />` to projects that used `IFormFile` through this package |
| Updates ignore storage-owned fields | use `Replace(id, upload)` to change content |
| `Store` throws instead of returning `null`; missing objects return `null` on every provider | catch `StorageException` |
| S3 `Retrieve` stream is at position 0 | a leftover `Seek(0)` is harmless |
| Azure `GetPublicPath` returns an absolute SAS URL | stop prefixing a host |
| LightInject composition roots removed | `AddTabTabGo...()` |
| `S3StorageProvider` / `BlobStorageProvider` constructors | resolve through DI; the old constructors are `[Obsolete]` |
| `PathService(IHostEnvironment, ...)` | DI is unaffected |
| `FileResult` fields are properties and `FileResult` is `IAsyncDisposable` | recompile; dispose it |
| `ImageSizeExtensions` is in `TabTabGo.Storage.Services` | add the `using` |
| `FileNotFoundException` / `TTGException` become `ApiException` (404/400) | update exception filters |
| `GetFile` / `GetImage` throw `ApiException` 404 `FILE_NOT_FOUND` (not `FileNotFoundException`) when the row or its object is missing, and `FileResult.ContentType` now comes from the **stored extension**, never from the media type the client sent (spec SB16, X-2) | catch `ApiException` and read `FileResult.ContentType` instead of the original upload's media type |
| A whole-entity `Update` keeps the stored value when the incoming `ReferenceId` / `Duration` (like `Title`, `Comment`, `ReferenceType`) is null (spec SB45); a consumer entity with a non-nullable `ReferenceId` always copies it | clear a value with a JSON patch (`Update(id, JsonObject)`) |
| The list filter converts `ReferenceType` / `ReferenceId` to the consumer entity's member type (string or enum, `long` or `long?`); an unknown enum name is 400 `FILTER_NOT_SUPPORTED` instead of a 500 (spec SB44) | none; query with a defined enum name |
| The obsolete `GetPublicPath(..., expiryDays)` **ignores `expiryDays`** on S3 and Azure and uses the provider default lifetime (S3 `ExpirationMinutes`, default 60; Azure `DefaultSasExpiry`, default 1 hour) (spec SB25) | call `GetPublicUrlAsync` with `PublicUrlOptions.ExpiresIn` when the lifetime matters |
| `FileService.Update(long, JObject)` (Newtonsoft) became `Update(long, JsonObject)` (System.Text.Json), Core 8 API | switch the argument type |
| `IPathService.PathSettings { get; }` is a new abstract member | custom `IPathService` implementers must add it |
| `FileService.PostCreate` / `GetImage` signatures changed (`CancellationToken`, nullable, `FileResult` is `IAsyncDisposable`) | recompile overrides and dispose the result |
| `StorageDbContext.OnConfiguring` is no longer overridden | none unless you derived from it and relied on the override |
| A container is exactly one path segment on every provider (`a/b` and `../x` are 400) | use single-segment container names |
| Updates run `IsValidToUpdate` on the stored row merged with the allow-listed client changes; `UpdateChanges` routes through the same allow-list | review any `IsValidToUpdate` override that read client-only fields |
| `FileType` must be a defined value (400 otherwise); `Unknown` on an update means "unchanged" | none |
| Container names are lower-cased with the invariant culture (6.x used the current culture: under tr-TR `Image` became `mage`) | a 6.x host that ran under a Turkish or Azerbaijani culture may have data in `mage`; copy it to `image` |
| Soft-deleted files are hidden from the inherited Core reads too; `Purge` is gated by `IsValidToPurge` and `PreDelete(file)` | none |
| Bulk deletes (`Delete(ids)`, `Delete(query)`, `Purge(ids)`) now also call the single-entity `PreDelete(file)` / `PostDelete(file)` | hosts that count hook calls |
| `ExtraProperties` of an upload **and of an update** are ignored unless `AllowMetadataExtraProperties` is set (then bounded to 32 keys / 16 KiB, 400 above); `IsCompressed` is `false` | set the option and the limits if you rely on client-supplied extras (spec row SB32) |
| `UpdatedDate` is set by the service on update, replace and soft delete; `CanDelete` is `false` for a missing or soft-deleted file | set `UpdatedBy` in `PreUpdate` or in your interceptor |
| An edited reference navigation on a tracked file is refused with 409 `TRACKED_STATE_CONFLICT` | do not edit tracked entities before calling the service |
| `StorageServiceOptions.MaxFileSizeBytes` defaults to 50 MiB and `ImageServiceOptions.MaxPixels` to 25 000 000 | raise them explicitly if you accept larger files |
| GIF/BMP/ICO thumbnails are PNG; JPEG quality 90 | none |
| `Delete(id)` / `Delete(ids)` are still **soft deletes** (`IsEnabled = false`, objects kept); a soft-deleted file is now hidden from every read and mutation by id | none. New: `FileService<TFile>.Purge(id)` / `Purge(ids)` hard-delete the row and remove the objects (class only, not on `IFileService`); `Delete(query)` stays a hard delete as in 6.x |
| `StorageDbContext` maps `File` | only matters if you generated migrations from it |
| `TabTabGo.Storage.WebApi` (never published) | removed; a minimal-API read package is planned |

## Building, testing, releasing

```bash
dotnet restore
dotnet build -c Release -warnaserror
dotnet test --solution TabTabGo.Storage.sln -c Release      # Microsoft.Testing.Platform runner (global.json)
dotnet test --solution TabTabGo.Storage.sln -c Release --no-build --coverlet --coverlet-output-format cobertura --results-directory coverage
python3 scripts/coverage-gate.py coverage                   # 85 % lines / 75 % branches; needs exactly one report per test project
# delete coverage/ before each local coverage run: the gate rejects a leftover extra report
python3 scripts/apicompat.py                                # needs the .NET 10 and .NET 11 SDKs (targeting packs); a missing pack or an unresolved reference fails
```

`global.json` pins the SDK (11.0.100). While `TabTabGo.Core` 11.0.0 is not on nuget.org, build against a local Core:

```bash
python3 scripts/local-core.py                       # packs Core v11 as 11.0.0-local.<sha> and writes nuget.local.config (git-ignored)
export TabTabGoCoreVersion=11.0.0-local.<sha>       # printed by the script; overrides the [11.0.0, 12.0.0) range
dotnet restore TabTabGo.Storage.sln --configfile nuget.local.config
dotnet build TabTabGo.Storage.sln -c Release -warnaserror --no-restore
```

The local packages live in `tabtabgo/.local-nuget` (never committed); the Core worktree is not touched.
**Unset the variable when you are done** (`unset TabTabGoCoreVersion`): a leftover `export` keeps every build on the
local Core even after 11.0.0 is published on nuget.org. Never publish
with the variable set: `release.yml` refuses it. Emulator tests (LocalStack 4.0, Azurite) need Docker and skip
themselves without it; set `TTG_SKIP_EMULATORS=true` to skip them explicitly.

API compatibility against the 10.0.0 libraries (additive-only) is checked by `python3 scripts/apicompat.py` (CI: the
published packages, SHA-256 pinned once 10.0.0 is published; locally `--baseline-dir` with packages packed from the v10 worktree;
every suppression in `compat/` would have to cite its spec row, and there are none); `python3 scripts/mutation-check.py` re-introduces the registered bugs
and proves a test kills each one; `Golden/capture/capture.py` re-captures the EF model golden files from the 6.0.8.4 sources.

**Releasing.** `.github/workflows/release.yml` publishes only from a tag `vMAJOR.MINOR.PATCH` (only stable tags are released: the guard refuses any pre-release suffix or build metadata) whose major
equals the target framework major, whose commit is on `releases/vMAJOR.MINOR.x/*`, whose version equals
`Directory.Build.props` `Version`, and whose Core dependency is stable. Releases wait for
manual approval in the `nuget-stable` environment; the repository variable `STABLE_PUBLISH_MODE=environment`
must be set or the workflow refuses to publish. Publishing uses nuget.org trusted publishing only: the repository
variable `NUGET_USER` (a variable, not a secret) names the trusted-publishing user, and there is no API-key fallback.
The publish job takes its scripts from the exact commit the guard resolved and downloads the packages outside the
workspace (`$RUNNER_TEMP/out`); the GitHub release step refuses a tag that moved. CI (`ci.yml`) never publishes.

## Accepted limits

- The symlink check of the file-system provider resolves links and then uses the path (check-then-use): a link swapped in
  between the check and the open by someone who can write inside the storage root is not prevented. Keep the root writable
  only by the application.
- Two concurrent requests for the same missing thumbnail may both generate and store it (identical bytes, last write wins).
- Thumbnail keys written by 6.x with a backslash separator cannot be addressed through `StoragePath`, so `Delete(query)` and
  `Purge` do not remove them.
- Edited **collection** navigations of a host `TFile` (for example a many-to-many tag list) cannot be detected through
  `IUnitOfWork`; they are neither restored nor refused. Contexts are per request: do not let untrusted code edit tracked entities
  before calling the service.
- Unicode "format" (Cf) characters are stripped from names, including ZWJ inside emoji sequences, so such names lose the joiner.
  The joining characters that Persian and Indic scripts rely on (ZWNJ U+200C and ZWJ U+200D) are removed from file names too,
  so a name written with them is stored and served without them; the visible letters are kept.
- Do not share a `DbContext` that holds untrusted changes with the service: change detection cannot see edited collection
  navigations, so such an edit is neither restored nor refused. Use a fresh context per request.
- Azure containers must never be derived from user input: a container name is configuration, not a request field.
- A 6.x host that ran under a Turkish or Azerbaijani culture may hold data in a container named `mage` (6.x lower-cased
  `Image` with the dotless i); v8 lower-cases invariantly, so that data is not found under `image` and has to be copied.

## License

MIT.
