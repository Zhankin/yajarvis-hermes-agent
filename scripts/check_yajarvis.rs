
// Appended only to the temporary copy of core/src/chatgpt.rs by check_yajarvis.py.
#[cfg(all(test, feature = "lua"))]
mod station_live_lua_fixture {
    use super::{Brain, Host};
    use serde_json::json;

    async fn ask(brain: &Brain, task: &str) -> String {
        brain.answer(task, |_| panic!("leaked history")).await.unwrap().text
    }

    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    async fn end_to_end() {
        let dir = std::path::PathBuf::from(std::env::var("STATION_FIXTURE").unwrap());
        assert_eq!(dir, std::env::current_dir().unwrap());
        let host = Host::new(dir, crate::plugins::Hooks::default());
        let id = "hermes-agent";
        host.load().await;
        assert!(host.text_plugins().iter().any(|p| p["id"] == id));
        // The native panel must allow setup before any manual fields are set.
        let start = host.card_action(id, "pair", Default::default()).await.unwrap();
        assert_eq!(start["prompt"]["type"], "password");
        assert_eq!(start["prompt"]["step"], "code");
        let bad_code = "invalid-code";
        let input = serde_json::from_value(json!({"step":"code","value":bad_code})).unwrap();
        let reply = host.card_action(id, "pair", input).await.unwrap();
        assert!(reply["message"].as_str().unwrap().contains("12"));
        assert!(host.list().iter().all(|p| !p.to_string().contains(bad_code)));
        let empty = host.card_action(id, "unpair", Default::default()).await.unwrap();
        assert!(empty["message"].as_str().unwrap().contains("Привязки по коду нет"));
        let config = json!({
            "bridge_url": std::env::var("STATION_ORIGIN").unwrap(),
            "station_token": std::env::var("STATION_BEARER").unwrap()
        });
        let configure = |settings: &serde_json::Value| {
            host.set_settings(id, settings.as_object().unwrap()).unwrap();
        };
        configure(&config);
        let answer = host.card_action(id, "check", Default::default()).await.unwrap();
        assert_eq!(answer["message"], "Связь с Гермесом установлена.");
        let brain = Brain::plugin(host.clone(), id);
        assert_eq!(ask(&brain, "Выбери цвет.").await, "Бирюзовый.");
        assert_eq!(ask(&brain, "Повтори.").await, "Бирюзовый.");
        assert_eq!(ask(&brain, "Новый разговор").await, "Начинаем новый разговор.");
        assert_eq!(ask(&brain, "Готово?").await, "Пока нет ответа для этой колонки.");
        assert_eq!(ask(&brain, "Напомни цвет.").await, "Цвет не задан.");
        // Two delegations from one question. Only the newer call may speak,
        // and it must retrieve the first result without replaying the command.
        let (first, second) = tokio::join!(
            ask(&brain, "Когда начинается фестиваль?"),
            async {
                tokio::time::sleep(std::time::Duration::from_millis(200)).await;
                ask(&brain, "С какого").await
            },
        );
        assert!(first.is_empty());
        assert_eq!(second, "Вот и ответ.");
        assert_eq!(ask(&brain, "Проверь ответ.").await, second);
        assert!(ask(&brain, "Проверь права.").await.contains("набор инструментов"));
        configure(&json!({"station_token": "x".repeat(40)}));
        assert!(ask(&brain, "Ещё проверка.").await.contains("токен"));
        configure(&config);
        let reset = host.card_action(id, "reset", Default::default()).await.unwrap();
        assert_eq!(reset["message"], "Начинаем новый разговор.");
        host.stop_all().await;
    }
}
