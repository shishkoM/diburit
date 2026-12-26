// Voice - כלי עזר קטן: מקריא טקסט בעברית לקובץ WAV, וממיר כל קובץ שמע ל-WAV.
// Voice.exe say <פלט.wav> <טקסט>      Voice.exe convert <קלט> <פלט.wav>
// Voice.exe record <פלט.wav>          מקליט שיחה, ראה Recorder.cs
// קוד יציאה: 0 הצליח, 2 אין קול עברי ב-Windows, 1 שגיאה אחרת
using System;
using System.IO;
using System.Linq;
using System.Threading;
using Windows.Foundation;
using Windows.Media.MediaProperties;
using Windows.Media.SpeechSynthesis;
using Windows.Media.Transcoding;
using Windows.Storage;
using Windows.Storage.Streams;

static class Voice
{
    static void Wait(IAsyncInfo op)
    {
        while (op.Status == AsyncStatus.Started) Thread.Sleep(5);
        if (op.Status != AsyncStatus.Completed) throw op.ErrorCode ?? new Exception("canceled");
    }

    static T Get<T>(IAsyncOperation<T> op) { Wait(op); return op.GetResults(); }

    static int Say(string path, string text)
    {
        var voice = SpeechSynthesizer.AllVoices.FirstOrDefault(v => v.Language.StartsWith("he", StringComparison.OrdinalIgnoreCase));
        if (voice == null) return 2;
        using (var synth = new SpeechSynthesizer { Voice = voice })
        using (var stream = Get(synth.SynthesizeTextToStreamAsync(text)))
        using (var reader = new DataReader(stream.GetInputStreamAt(0)))
        {
            var load = reader.LoadAsync((uint)stream.Size);
            Wait(load);
            var data = new byte[load.GetResults()];
            reader.ReadBytes(data);
            File.WriteAllBytes(path, data);
        }
        return 0;
    }

    static int Convert(string from, string to)
    {
        var source = Get(StorageFile.GetFileFromPathAsync(from));
        var folder = Get(StorageFolder.GetFolderFromPathAsync(Path.GetDirectoryName(to)));
        var target = Get(folder.CreateFileAsync(Path.GetFileName(to), CreationCollisionOption.ReplaceExisting));
        var coder = new MediaTranscoder();
        var minute = TimeSpan.FromSeconds(60);
        if (Get(source.Properties.GetMusicPropertiesAsync()).Duration > minute) coder.TrimStopTime = minute;
        var ready = Get(coder.PrepareFileTranscodeAsync(source, target, MediaEncodingProfile.CreateWav(AudioEncodingQuality.High)));
        if (!ready.CanTranscode) throw new Exception("cannot transcode: " + ready.FailureReason);
        var job = ready.TranscodeAsync();
        Wait(job);
        job.GetResults();
        return 0;
    }

    [MTAThread]
    static int Main(string[] a)
    {
        try { return a[0] == "record" ? Recorder.Run(a[1]) : a[0] == "say" ? Say(a[1], a[2]) : Convert(a[1], a[2]); }
        catch (Exception ex) { Console.Error.WriteLine(ex.ToString()); return 1; }
    }
}
