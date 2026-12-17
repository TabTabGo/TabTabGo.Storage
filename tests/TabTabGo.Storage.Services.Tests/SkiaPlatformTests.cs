using System.Runtime.InteropServices;
using SkiaSharp;
using Xunit;

namespace TabTabGo.Storage.Services.Tests;

// Spec 14.9.5 (T16-1, T16-2). The native Skia library for this OS must load and belong to the milestone the managed
// SkiaSharp assembly was built for; a managed / native mismatch (Dependabot PR #13) fails here, by name, instead of
// as a type-initializer exception in the first image call. The loaded SkiaSharp major is the declared one: a new
// major is a library decision (ADR), not a dependency bump. Same file on every line.
public class SkiaPlatformTests(ITestOutputHelper output)
{
    [Fact]
    public void NativeLibrary_Loads_AndMatchesManagedMilestone()
    {
        output.WriteLine($"OS: {RuntimeInformation.OSDescription}");
        output.WriteLine($"Runtime: {RuntimeInformation.FrameworkDescription}");
        output.WriteLine($"Runtime identifier: {RuntimeInformation.RuntimeIdentifier}");
        output.WriteLine($"Process architecture: {RuntimeInformation.ProcessArchitecture}");
        output.WriteLine($"Managed SkiaSharp: {typeof(SKBitmap).Assembly.GetName().Version}");

        var compatible = SkiaSharpVersion.CheckNativeLibraryCompatible(throwIfIncompatible: true);

        output.WriteLine($"Native Skia: {SkiaSharpVersion.Native} (minimum {SkiaSharpVersion.NativeMinimum})");
        Assert.True(compatible);
        Assert.Equal(SkiaSharpVersion.NativeMinimum.Major, SkiaSharpVersion.Native.Major);
    }

    [Fact]
    public void ManagedSkiaSharp_IsMajor4() =>
        Assert.Equal(4, typeof(SKBitmap).Assembly.GetName().Version!.Major);
}
