# TabTabGo.Storage.FileStorage

`IStorageProvider` on the local file system.

```csharp
services.AddTabTabGoFileStorage(configuration.GetSection("PathSettings"));
```

```json
{
  "PathSettings": {
    "RootPath": "/var/lib/myapp/files",
    "DateFormat": "yyyyMMdd",
    "PublicBaseUrl": "https://files.example.com",
    "FileTypePaths": { "Image": "images", "PDF": "pdf" }
  }
}
```

- `RootPath`: relative values resolve against the content root (`IHostEnvironment.ContentRootPath`); absolute values
  are kept. **Keep it outside the web root**; a warning is logged otherwise.
- `FileTypePaths`: container (file type) to folder under `RootPath`, case-insensitive. An unmapped container uses a
  folder named after the container. Backslashes in configuration written on Windows are treated as separators.
- `DateFormat`: format of the UTC date folder for generated names (default `yyyyMMdd`).
- `PublicBaseUrl`: the URL that serves `RootPath` if your host exposes it. `GetPublicUrlAsync` returns
  `PublicBaseUrl/<folder>/<path>`, or `null` when it is not set.

Behaviour: every path is normalised and must stay under the container root (traversal, rooted paths and **symbolic links
that lead out of the root**, and path segments longer than 255 UTF-8 bytes, throw a 400 `StorageException`; a root that is itself a link is fine); nested folders are created; overwriting writes go to a temporary file in the same folder and are moved into
place (readers never see a partial file); `Overwrite = false` claims the name with an exclusive create (exactly one concurrent
writer wins, a failed write leaves no partial file); generated names are unique under concurrency; `OpenReadAsync` returns a
`FileStream`; deleting a missing file is a no-op. The provider is a thread-safe singleton and uses `TimeProvider` (UTC).
On Windows an overwrite of an object that is open (by any reader, including this provider's `OpenReadAsync` streams, IIS,
backup or antivirus), read-only, delete-pending or protected by a deny-delete permission is refused with a 409
`StorageException` `STORAGE_OBJECT_LOCKED`. The object keeps its old content; retry, or write to a new path. A 409 that
persists on one object points at its permissions (see the inner exception). Deleting an object while it is being read
works on every OS. On Linux and macOS the overwrite replaces the object and open readers keep the old content.

## Requirements

`PathService` needs an `IHostEnvironment` (`Microsoft.Extensions.Hosting.Abstractions`, part of the platform on net11.0) to resolve a relative `RootPath` against the content root. The Generic Host / `WebApplication` registers one; a bare `ServiceCollection` must register its own (`services.AddSingleton<IHostEnvironment>(...)`).
