using System.Drawing;
using System.Runtime.InteropServices;
using SkiaSharp;
using TabTabGo.Storage.TestKit;
using Xunit;

namespace TabTabGo.Storage.Services.Tests;

// Spec 14.9.5 (T16-3): ImageService output must not change when the image library moves. The goldens in
// tests/TabTabGo.Storage.TestKit/Golden/images are the outputs of the published 8.0.0, captured once:
//   tag v8.0.0 (0c828f7), SkiaSharp 3.119.4 (native 119.0), macOS arm64 (Darwin 27.2.0, osx-arm64),
//   .NET SDK 8.0.405 (runtime 8.0.12), on 2026-12-17,
//   with this file, TestImages.Gradient and the TestKit copy rule copied into a throwaway worktree of the tag and
//   TTG_CAPTURE_IMAGE_GOLDENS set. One golden set serves all three lines.
// Tolerances are fixed (never widened in a library bump): PNG every channel within 2 (float paths differ per CPU);
// JPEG / WEBP PSNR at least 40 dB (lossy encoders may take other SIMD paths per CPU).
// To capture again: set TTG_CAPTURE_IMAGE_GOLDENS to a folder; the test then writes its outputs there and compares
// nothing. Same file on every line.
public class ImageServiceGoldenTests(ITestOutputHelper output)
{
    private const string CaptureVariable = "TTG_CAPTURE_IMAGE_GOLDENS";
    private const int MaxPngChannelDifference = 2;
    private const double MinLossyPsnr = 40.0;

    private readonly ImageService _service = new();

    [Theory]
    [InlineData("png-down")]
    [InlineData("png-crop")]
    [InlineData("png-up")]
    [InlineData("jpg-down")]
    [InlineData("webp-down")]
    [InlineData("exif1")]
    [InlineData("exif2")]
    [InlineData("exif3")]
    [InlineData("exif4")]
    [InlineData("exif5")]
    [InlineData("exif6")]
    [InlineData("exif7")]
    [InlineData("exif8")]
    public void Output_MatchesGolden_8_0_0(string name)
    {
        var (input, size, format, crop) = Case(name);
        var file = $"{name}.{format}";

        using var resized = new MemoryStream();
        _service.Resize(new MemoryStream(input), size, resized, format, crop, null);
        var actual = resized.ToArray();

        var captureFolder = Environment.GetEnvironmentVariable(CaptureVariable);
        if (!string.IsNullOrEmpty(captureFolder))
        {
            Directory.CreateDirectory(captureFolder);
            File.WriteAllBytes(Path.Combine(captureFolder, file), actual);
            output.WriteLine($"captured {file} ({actual.Length} bytes) on {RuntimeInformation.OSDescription}");
            return;
        }

        var expected = File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "Golden", "images", file));
        using var expectedBitmap = SKBitmap.Decode(expected);
        using var actualBitmap = SKBitmap.Decode(actual);
        Assert.NotNull(expectedBitmap);
        Assert.NotNull(actualBitmap);
        Assert.Equal((expectedBitmap.Width, expectedBitmap.Height), (actualBitmap.Width, actualBitmap.Height));

        var (maxDifference, psnr) = Compare(expectedBitmap, actualBitmap);
        var observed = $"{file} on {RuntimeInformation.RuntimeIdentifier}: max channel difference {maxDifference}, " +
            $"PSNR {psnr:F2} dB";
        output.WriteLine(observed);
        if (format == "png")
        {
            Assert.True(maxDifference <= MaxPngChannelDifference,
                $"{observed}; a PNG output may differ by at most {MaxPngChannelDifference} per channel.");
        }
        else
        {
            Assert.True(psnr >= MinLossyPsnr,
                $"{observed}; a lossy output needs a PSNR of at least {MinLossyPsnr} dB.");
        }
    }

    // Inputs per spec 14.9.5: 96x64 downscaled and cropped, 16x12 upscaled, and a 48x32 JPEG (quality 95) carrying
    // each EXIF orientation, resized to its oriented size (orientations 5-8 swap width and height).
    private static (byte[] Input, Size Size, string Format, bool Crop) Case(string name) => name switch
    {
        "png-down" => (TestImages.Gradient(96, 64, SKEncodedImageFormat.Png, 100), new Size(24, 16), "png", false),
        "png-crop" => (TestImages.Gradient(96, 64, SKEncodedImageFormat.Png, 100), new Size(20, 20), "png", true),
        "png-up" => (TestImages.Gradient(16, 12, SKEncodedImageFormat.Png, 100), new Size(48, 36), "png", false),
        "jpg-down" => (TestImages.Gradient(96, 64, SKEncodedImageFormat.Png, 100), new Size(24, 16), "jpg", false),
        "webp-down" => (TestImages.Gradient(96, 64, SKEncodedImageFormat.Png, 100), new Size(24, 16), "webp", false),
        _ when name.StartsWith("exif", StringComparison.Ordinal) => Exif(ushort.Parse(name[4..])),
        _ => throw new ArgumentOutOfRangeException(nameof(name), name, "Unknown golden case."),
    };

    private static (byte[] Input, Size Size, string Format, bool Crop) Exif(ushort orientation)
    {
        var jpeg = TestImages.Gradient(48, 32, SKEncodedImageFormat.Jpeg, 95);
        var size = orientation >= 5 ? new Size(32, 48) : new Size(48, 32);
        return (TestImages.WithExifOrientation(jpeg, orientation), size, "png", false);
    }

    // Maximum absolute difference over R, G, B and A, and the PSNR over R, G and B (infinite when identical).
    private static (int MaxDifference, double Psnr) Compare(SKBitmap expected, SKBitmap actual)
    {
        var maxDifference = 0;
        double squaredError = 0;
        for (var y = 0; y < expected.Height; y++)
        {
            for (var x = 0; x < expected.Width; x++)
            {
                var e = expected.GetPixel(x, y);
                var a = actual.GetPixel(x, y);
                int[] differences = [e.Red - a.Red, e.Green - a.Green, e.Blue - a.Blue, e.Alpha - a.Alpha];
                maxDifference = Math.Max(maxDifference, differences.Max(Math.Abs));
                squaredError += differences.Take(3).Sum(d => (double)d * d);
            }
        }

        var meanSquaredError = squaredError / (expected.Width * expected.Height * 3.0);
        var psnr = meanSquaredError == 0 ? double.PositiveInfinity : 10 * Math.Log10(255.0 * 255.0 / meanSquaredError);
        return (maxDifference, psnr);
    }
}
