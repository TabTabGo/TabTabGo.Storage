using System.Buffers.Binary;
using System.IO.Hashing;
using TabTabGo.Storage.TestKit;
using Xunit;

namespace TabTabGo.Storage.Services.Tests;

// Spec 14.9.5 (T16-4). System.IO.Hashing is used only by the TestKit, to write the CRC of hand-made PNG chunks; these
// known values keep those fixtures valid across a System.IO.Hashing bump. Same file on every line.
public class TestKitHashingTests
{
    [Fact]
    public void Crc32_StandardCheckValue()
    {
        var crc = new Crc32();

        crc.Append("123456789"u8);
        var hash = crc.GetCurrentHash();

        // The CRC-32 (IEEE) check value 0xCBF43926, which GetCurrentHash returns little-endian.
        Assert.Equal(new byte[] { 0x26, 0x39, 0xF4, 0xCB }, hash);
        Assert.Equal(0xCBF43926u, BinaryPrimitives.ReadUInt32LittleEndian(hash));
    }

    [Fact]
    public void PngDeclaring_IendChunkCrc_IsKnownValue()
    {
        var png = TestImages.PngDeclaring(1, 1);

        // Every valid PNG ends with the empty IEND chunk, whose CRC is always AE 42 60 82.
        Assert.Equal(new byte[] { 0xAE, 0x42, 0x60, 0x82 }, png[^4..]);
    }
}
