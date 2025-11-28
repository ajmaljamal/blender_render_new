using System.Threading.Tasks;
using UnityEngine;
using TMPro;

public class PythonDemo : MonoBehaviour
{
    public TextMeshProUGUI ResultText;

    // Point to your script; in build, copy it next to the exe or put in StreamingAssets and resolve to a real path.
    public string pythonScriptPath;
    public string scriptArgs = "--who Unity --count 3";

    private async void Start()
    {
        try
        {
            var (code, so, se) = await RunPython.ExecAsync(null, pythonScriptPath, scriptArgs, timeoutMs: 1000);
            Debug.Log($"Python exit: {code}\nOUT:\n{so}\nERR:\n{se}");

            ResultText.text = so;


            if (!string.IsNullOrEmpty(se))
                ResultText.text = se;

        }
        catch (System.Exception ex)
        {
            Debug.LogError(ex);
        }
    }
}
