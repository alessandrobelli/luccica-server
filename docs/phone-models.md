# Speech models for on-phone sync

To sync an audiobook without a server, the phone needs a speech model for the book's language. English and
Italian have a standard one (**Settings → Sync → Languages on this phone → Download**). For another language, or
to try a different model, add one from Hugging Face.

## Adding a model

1. In the app: **Settings → Sync → Add another language**.
2. Paste the model's name, like `jonatasgrosman/wav2vec2-large-xlsr-53-french`, or its link. The app checks it
   before downloading.
3. Pick the language of the books and tap **Download**. The app then checks that it runs on your phone, and how
   fast.
4. Tap **Test quality** with a story in that language that has its audiobook. It does not need to be synced.

Each language uses one model. For a new language the added one is used straight away; for English or Italian,
tap **Use it**.

## What the checks mean

| Check | What it means |
|---|---|
| Speech model of the right kind | A CTC speech model (wav2vec2, HuBERT, WavLM…). Others, such as Whisper, cannot be used. |
| Phone-ready file | It has an ONNX file. Compressed (int8) ones are about 3–4× smaller, and usually faster. |
| Writes letters | It spells words letter by letter. Models that write word pieces cannot be used. |
| License | "Personal use only" is fine for your own books. "No license stated" means the author has not said. |
| Runs on this phone | It loads and works. 10× means a 10-hour book takes about an hour. |

## Quality test

The model listens to the first 2 minutes, and the app counts how many of the words it heard are in the text, in
order. Opening music or a long introduction lowers the score a little.

| Result | Meaning |
|---|---|
| **Good** (75 % or more) | The highlight follows the voice well. The standard Italian model scores 80 % on a human narrator. |
| **Usable** (50–75 %) | It works, with some places out of step. |
| **Poor** (under 50 %) | Try another model. |

## Finding a model

Search Hugging Face for
[wav2vec2 speech recognition models](https://huggingface.co/models?pipeline_tag=automatic-speech-recognition&search=wav2vec2)
and add your language, for example "wav2vec2 french". Good signs:

- **wav2vec2**, **xlsr** or **hubert** in the name;
- many downloads, and a low error rate (WER) on its page;
- an **onnx** folder with `model_int8.onnx` or `model_quantized.onnx`: it is phone-ready.

`jonatasgrosman` covers many European languages; `Xenova` and `onnx-community` publish phone-ready versions of
popular models.

## Converting a model that has no ONNX file

On a computer with Python (no graphics card needed; a large model takes a few minutes and a few GB of memory):

```sh
git clone https://github.com/alessandrobelli/raccontami-server
cd raccontami-server
python -m venv env && . env/bin/activate      # on Windows: env\Scripts\activate
pip install torch transformers onnx onnxruntime
python tools/export_phone_model.py jonatasgrosman/wav2vec2-large-xlsr-53-french out
```

It writes `<name>.int8.onnx` and `<name>.vocab.json` to `out/`. Then either:

- copy both to the phone and use **Settings → Sync → Languages on this phone → Import from files**; or
- upload both to your own Hugging Face model and add that in the app.

## Limits

- Added languages sync your own audiobooks; they are not read aloud.
- Numbers written as digits are not matched; the words around them still are.
- Models over 1.5 GB are refused; over 450 MB they work, but slowly.
