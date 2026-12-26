package models;

public class LoginRequest {
    String userName;
    String password;

    public LoginRequest(String userName, String password) {
        this.userName = userName;
        this.password = password;
    }
}
