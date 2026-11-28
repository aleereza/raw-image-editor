import { mount } from "svelte";
import Taste from "./Taste.svelte";
import "../app.css";

const target = document.getElementById("app");
if (!target) throw new Error("no #app element");
export default mount(Taste, { target });
